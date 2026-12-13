package com.example.lms.vector;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.stream.Collectors;
import org.springframework.context.annotation.Primary;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;

import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;


import dev.langchain4j.store.embedding.filter.Filter;
import dev.langchain4j.store.embedding.filter.comparison.ContainsString;
import dev.langchain4j.store.embedding.filter.comparison.IsEqualTo;
import dev.langchain4j.store.embedding.filter.comparison.IsGreaterThan;
import dev.langchain4j.store.embedding.filter.comparison.IsGreaterThanOrEqualTo;
import dev.langchain4j.store.embedding.filter.comparison.IsIn;
import dev.langchain4j.store.embedding.filter.comparison.IsLessThan;
import dev.langchain4j.store.embedding.filter.comparison.IsLessThanOrEqualTo;
import dev.langchain4j.store.embedding.filter.comparison.IsNotEqualTo;
import dev.langchain4j.store.embedding.filter.comparison.IsNotIn;
import dev.langchain4j.store.embedding.filter.logical.And;
import dev.langchain4j.store.embedding.filter.logical.Not;
import dev.langchain4j.store.embedding.filter.logical.Or;
/**
 * FederatedEmbeddingStore composes multiple {@link EmbeddingStore} instances
 * into a single store.  During search operations it consults the
 * {@link TopicRoutingSettings} to determine how many results to request
 * from each store based on the desired topK and the inferred topic.  It
 * then merges, normalises and deduplicates the results to produce a
 * unified list.  Write operations fan-out to all stores but failures in
 * any individual store are suppressed (fail-soft).
 */
@Component
@Primary
public class FederatedEmbeddingStore implements EmbeddingStore<TextSegment> {
    private static final Logger log = LoggerFactory.getLogger(FederatedEmbeddingStore.class);
    /** Simple wrapper of a named EmbeddingStore. */
    public record NamedStore(String id, EmbeddingStore<TextSegment> store) {}
    private record StoreMatch(String storeId, EmbeddingMatch<TextSegment> match) {}
    private static final Pattern TOPIC_FILTER_TOSTRING_PATTERN =
            Pattern.compile("key\\s*=\\s*'topic'\\s*,\\s*.*?value\\s*=\\s*'(.*?)'");

    /** Internal request-context bridge; child links live only for their owning search worker. */
    public interface SearchObservations extends java.util.function.Function<EmbeddingSearchRequest, AtomicBoolean> {
        Runnable link(AtomicBoolean parent, EmbeddingSearchRequest child);
    }

    /** Record a fail-soft leaf failure without changing its public result contract. */
    public static void markSearchFailure(EmbeddingSearchRequest request) {
        try {
            AtomicBoolean observation = searchObservation(request);
            if (observation != null) observation.set(false);
        } catch (RuntimeException incompatibleObservation) {
            log.debug("[vector] fail-soft observation unavailable");
        }
    }

    private static AtomicBoolean searchObservation(EmbeddingSearchRequest request) {
        Object observations = TraceStore.get("vector.federated.zeroCacheObservations");
        if (observations instanceof java.util.function.Function<?, ?> lookup) {
            @SuppressWarnings("unchecked")
            Object value = ((java.util.function.Function<EmbeddingSearchRequest, ?>) lookup).apply(request);
            if (value instanceof AtomicBoolean eligible) return eligible;
        }
        return null;
    }

    /** Per-invocation primary write facts; optional mirrors are not receipt targets. */
    public interface ReceiptWriter {
        List<WriteTarget> addAllWithReceipt(List<String> ids, List<Embedding> embeddings, List<TextSegment> segments);
    }
    public record WriteTarget(String requestedId, String id, String namespace, String writerId) {
        @Override public String toString() { return "WriteTarget[writer=" + writerId + "]"; }
    }

    public static List<WriteTarget> primaryTargets(EmbeddingStore<TextSegment> writer,
            List<String> requestedIds, List<String> actualIds) {
        while (writer instanceof FingerprintAwareEmbeddingStore fingerprint) writer = fingerprint.primaryWriteDelegate();
        if (actualIds == null || actualIds.size() != requestedIds.size()
                || actualIds.stream().anyMatch(id -> id == null || id.isBlank())
                || new HashSet<>(actualIds).size() != actualIds.size()) {
            throw new RuntimeException(new TimeoutException("primary_write_identity_unconfirmed"));
        }
        String namespace = "not_observed", writerId = "not_observed";
        if (writer instanceof com.example.lms.service.vector.UpstashVectorStoreAdapter upstash) {
            namespace = upstash.namespace(); writerId = "upstash";
        } else if (writer instanceof com.example.lms.service.vector.PineconeVectorStoreAdapter pinecone) {
            namespace = pinecone.namespace(); writerId = "pinecone";
        } else if (writer instanceof dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore<?>) {
            namespace = "not_applicable"; writerId = "memory";
        }
        List<WriteTarget> targets = new ArrayList<>();
        for (int i = 0; i < requestedIds.size(); i++) {
            targets.add(new WriteTarget(requestedIds.get(i), actualIds.get(i), namespace, writerId));
        }
        return List.copyOf(targets);
    }

    public static List<WriteTarget> writeWithReceipt(EmbeddingStore<TextSegment> store,
            List<String> ids, List<Embedding> embeddings, List<TextSegment> segments) {
        if (store instanceof FederatedEmbeddingStore federation) return federation.addAllWithReceipt(ids, embeddings, segments);
        if (store instanceof ReceiptWriter writer) return writer.addAllWithReceipt(ids, embeddings, segments);
        store.addAll(ids, embeddings, segments);
        return primaryTargets(store, ids, ids);
    }

    public List<WriteTarget> addAllWithReceipt(List<String> ids, List<Embedding> embeddings, List<TextSegment> segments) {
        Map<String, List<WriteTarget>> targets = new ConcurrentHashMap<>();
        FederatedWriteResult result = writeAllWithinDeadline(ids, embeddings, segments, searchTimeoutMs, targets);
        if (result.succeededCount() != stores.size()) {
            if (result.outcomes().values().stream().anyMatch(s -> s == FederatedStoreWriteStatus.UNKNOWN_COMMIT
                    || s == FederatedStoreWriteStatus.DEADLINE_EXCEEDED || s == FederatedStoreWriteStatus.WORKER_UNFINISHED)) {
                throw new RuntimeException(new TimeoutException("federated_write_unconfirmed"));
            }
            throw new IllegalStateException("federated_required_write_failed");
        }
        return stores.stream().flatMap(s -> targets.getOrDefault(s.id(), List.of()).stream()).toList();
    }

    private static boolean commitTimeout(Throwable failure) {
        for (Throwable cause = failure; cause != null; cause = cause.getCause()) {
            if (cause instanceof TimeoutException || cause instanceof java.net.SocketTimeoutException) return true;
            if (cause.getCause() == cause) break;
        }
        return false;
    }

    enum FederatedStoreWriteStatus {
        SUCCEEDED,
        DEADLINE_EXCEEDED,
        WORKER_UNFINISHED,
        UNKNOWN_COMMIT,
        FAILED
    }

    record FederatedWriteResult(Map<String, FederatedStoreWriteStatus> outcomes,
                                int succeededCount) {
        FederatedWriteResult {
            outcomes = Collections.unmodifiableMap(new LinkedHashMap<>(outcomes));
            succeededCount = Math.max(0, succeededCount);
        }
    }

    private final List<NamedStore> stores;
    private final TopicRoutingSettings routing;
    private final long searchTimeoutMs;
    private final int maxParallelism;
    private final ExecutorService pool;
    private static final class StoreAdmission {
        private final Semaphore semaphore = new Semaphore(1, true);
        private final AtomicInteger timedOutWorkers = new AtomicInteger(0);
    }

    private final Map<NamedStore, StoreAdmission> storeAdmissions;

    // Use a context-aware pool so MDC/GuardContext survives on pooled workers.
    // (Even if the vector store itself doesn't rely on GuardContext today, downstream
    // stores or tracing often do.)
    private static ExecutorService newPool(int maxParallelism) {
        int threads = Math.max(1, Math.min(64, maxParallelism));
        AtomicInteger seq = new AtomicInteger();
        return new ContextAwareExecutorService(
                Executors.newFixedThreadPool(threads, r -> {
                    Thread t = new Thread(r, "vec-federated-" + seq.incrementAndGet());
                    t.setDaemon(true);
                    return t;
                }));
    }


    // MERGE_HOOK:PROJ_AGENT::FED_STORE_LIST_BEAN_INJECT_V1
    @Autowired
    public FederatedEmbeddingStore(
            @Qualifier("federatedEmbeddingStores") ObjectProvider<List<NamedStore>> storesProvider,
            TopicRoutingSettings routing,
            @Value("${vector.federated.search-timeout-ms:5000}") long searchTimeoutMs,
            @Value("${vector.federated.max-parallelism:8}") int maxParallelism
    ) {
        List<NamedStore> resolved = (storesProvider == null)
                ? Collections.emptyList()
                : storesProvider.getIfAvailable(Collections::emptyList);
        this.stores = (resolved == null) ? Collections.emptyList() : List.copyOf(resolved);
        this.routing = routing == null ? new TopicRoutingSettings(Collections.emptyMap(), 1) : routing;
        this.searchTimeoutMs = Math.max(50L, searchTimeoutMs);
        this.maxParallelism = Math.max(1, maxParallelism);
        this.pool = newPool(this.maxParallelism);
        this.storeAdmissions = newStoreAdmissions(this.stores);
    }

    FederatedEmbeddingStore(List<NamedStore> stores,
                            TopicRoutingSettings routing,
                            long searchTimeoutMs,
                            int maxParallelism) {
        this.stores = stores == null ? Collections.emptyList() : List.copyOf(stores);
        this.routing = routing == null ? new TopicRoutingSettings(Collections.emptyMap(), 1) : routing;
        this.searchTimeoutMs = Math.max(50L, searchTimeoutMs);
        this.maxParallelism = Math.max(1, maxParallelism);
        this.pool = newPool(this.maxParallelism);
        this.storeAdmissions = newStoreAdmissions(this.stores);
    }
    @PostConstruct
    void logInitialization() {
        if (stores == null || stores.isEmpty()) {
            log.warn("FederatedEmbeddingStore initialized with 0 underlying store(s). " +
                    "Vector search will always return empty results. " +
                    "Check FederatedVectorStorePatchConfig / EmbeddingStore beans.");
        } else {
            List<String> ids = safeStoreIds(stores.stream().map(NamedStore::id).toList());
            log.info("FederatedEmbeddingStore initialized with {} store(s): {} timeoutMs={} maxParallelism={}",
                    ids.size(), ids, searchTimeoutMs, maxParallelism);
        }
    }

    @PreDestroy
    void shutdownPool() {
        try {
            pool.shutdownNow();
        } catch (Exception ignore) {
            logSuppressed("pool.shutdown", ignore);
        }
    }

    /**
     * Return an immutable list of the identifiers for the underlying stores
     * composing this FederatedEmbeddingStore.  When no stores are present
     * an empty list is returned.  This method can be used for diagnostics
     * and logging of the vector routing configuration.
     *
     * @return list of store identifiers, never {@code null}
     */
    public List<String> describeStoreIds() {
        if (stores == null || stores.isEmpty()) {
            return java.util.Collections.emptyList();
        }
        return stores.stream().map(NamedStore::id).collect(java.util.stream.Collectors.toUnmodifiableList());
    }

    @Override
    public String add(dev.langchain4j.data.embedding.Embedding embedding) {
        String id = UUID.randomUUID().toString();
        add(id, embedding, null);
        return id;
    }

    @Override
    public void add(String id, dev.langchain4j.data.embedding.Embedding embedding) {
        add(id, embedding, null);
    }

    @Override
    public String add(dev.langchain4j.data.embedding.Embedding embedding, TextSegment embedded) {
        String id = UUID.randomUUID().toString();
        add(id, embedding, embedded);
        return id;
    }

    @Override
    public List<String> addAll(List<dev.langchain4j.data.embedding.Embedding> embeddings) {
        List<String> ids = new ArrayList<>();
        for (int i = 0; i < embeddings.size(); i++) {
            ids.add(UUID.randomUUID().toString());
        }
        addAll(ids, embeddings, Collections.nCopies(embeddings.size(), null));
        return ids;
    }

    @Override
    public List<String> addAll(List<dev.langchain4j.data.embedding.Embedding> embeddings, List<TextSegment> segments) {
        List<String> ids = new ArrayList<>();
        for (int i = 0; i < embeddings.size(); i++) {
            ids.add(UUID.randomUUID().toString());
        }
        addAll(ids, embeddings, segments);
        return ids;
    }

    private void add(String id, dev.langchain4j.data.embedding.Embedding embedding, TextSegment segment) {
        addAll(List.of(id), List.of(embedding), Collections.singletonList(segment));
    }
    @Override
    public void addAll(List<String> ids, List<dev.langchain4j.data.embedding.Embedding> embeddings, List<TextSegment> segments) {
        FederatedWriteResult result = writeAllWithinDeadline(ids, embeddings, segments, searchTimeoutMs);
        if (result.succeededCount() == 0) {
            List<String> failed = result.outcomes().entrySet().stream()
                    .filter(entry -> entry.getValue() != FederatedStoreWriteStatus.SUCCEEDED)
                    .map(entry -> entry.getKey() + ":" + entry.getValue().name())
                    .toList();
            throw new IllegalStateException("Federated addAll failed on all stores: " + String.join(",", failed));
        }
    }

    FederatedWriteResult writeAllWithinDeadline(
            List<String> ids,
            List<dev.langchain4j.data.embedding.Embedding> embeddings,
            List<TextSegment> segments,
            long timeoutMs) {
        return writeAllWithinDeadline(ids, embeddings, segments, timeoutMs, null);
    }

    private FederatedWriteResult writeAllWithinDeadline(
            List<String> ids, List<Embedding> embeddings, List<TextSegment> segments,
            long timeoutMs, Map<String, List<WriteTarget>> receiptTargets) {
        if (stores == null || stores.isEmpty()) {
            throw new IllegalStateException("FederatedEmbeddingStore has no upstream stores (stores=empty)");
        }

        List<String> admittedIds = stableList(ids);
        List<dev.langchain4j.data.embedding.Embedding> admittedEmbeddings = stableList(embeddings);
        List<TextSegment> admittedSegments = stableList(segments);
        long deadlineNanos = deadlineAfterMillis(timeoutMs);
        ExecutorCompletionService<WriteWorkerResult> completions = new ExecutorCompletionService<>(pool);
        List<WriteTask> tasks = new ArrayList<>();
        Map<Future<WriteWorkerResult>, WriteTask> tasksByFuture = new IdentityHashMap<>();
        Map<String, FederatedStoreWriteStatus> outcomes = new LinkedHashMap<>();
        int unfinishedCount = 0;

        for (NamedStore ns : stores) {
            String safeId = safeStoreId(ns.id());
            if (remainingNanos(deadlineNanos) <= 0L) {
                outcomes.put(safeId, FederatedStoreWriteStatus.DEADLINE_EXCEEDED);
                continue;
            }
            WorkerLease lease = tryAcquireWriteWorkerLease(ns);
            if (lease == null) {
                outcomes.put(safeId, FederatedStoreWriteStatus.WORKER_UNFINISHED);
                unfinishedCount++;
                continue;
            }
            try {
                Future<WriteWorkerResult> future = completions.submit(() -> {
                    if (!lease.begin()) {
                        return new WriteWorkerResult(FederatedStoreWriteStatus.FAILED, System.nanoTime());
                    }
                    try {
                        FederatedStoreWriteStatus status = writeToStore(
                                ns, admittedIds, admittedEmbeddings, admittedSegments, receiptTargets);
                        return new WriteWorkerResult(status, System.nanoTime());
                    } finally {
                        lease.finish();
                    }
                });
                WriteTask task = new WriteTask(ns.id(), lease, future);
                tasks.add(task);
                tasksByFuture.put(future, task);
            } catch (RejectedExecutionException rejected) {
                lease.cancelBeforeStart();
                outcomes.put(safeId, FederatedStoreWriteStatus.FAILED);
            }
        }

        Set<Future<WriteWorkerResult>> collected = Collections.newSetFromMap(new IdentityHashMap<>());
        boolean callerInterrupted = false;
        while (collected.size() < tasks.size()) {
            long remaining = remainingNanos(deadlineNanos);
            if (remaining <= 0L) {
                break;
            }
            Future<WriteWorkerResult> completedFuture;
            try {
                completedFuture = completions.poll(remaining, TimeUnit.NANOSECONDS);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                callerInterrupted = true;
                break;
            }
            if (completedFuture == null) {
                break;
            }
            collected.add(completedFuture);
            WriteTask task = tasksByFuture.get(completedFuture);
            try {
                WriteWorkerResult completed = completedFuture.get();
                outcomes.put(safeStoreId(task.storeId()),
                        completed.completedNanos() - deadlineNanos <= 0L
                                ? completed.status()
                                : FederatedStoreWriteStatus.DEADLINE_EXCEEDED);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                callerInterrupted = true;
                break;
            } catch (CancellationException cancelled) {
                outcomes.put(safeStoreId(task.storeId()), FederatedStoreWriteStatus.DEADLINE_EXCEEDED);
            } catch (ExecutionException failed) {
                outcomes.put(safeStoreId(task.storeId()), FederatedStoreWriteStatus.FAILED);
            }
        }

        for (WriteTask task : tasks) {
            if (collected.contains(task.future())) {
                continue;
            }
            if (task.future().isDone() && !task.future().isCancelled()) {
                try {
                    WriteWorkerResult completed = task.future().get();
                    if (completed.completedNanos() - deadlineNanos <= 0L) {
                        outcomes.put(safeStoreId(task.storeId()), completed.status());
                        continue;
                    }
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    callerInterrupted = true;
                } catch (ExecutionException | CancellationException ignored) {
                    logSuppressed("write.collect", ignored);
                }
            }
            boolean workerUnfinished = cancelWithoutInterrupt(task.lease(), task.future());
            outcomes.put(safeStoreId(task.storeId()), FederatedStoreWriteStatus.DEADLINE_EXCEEDED);
            if (workerUnfinished) {
                unfinishedCount++;
            }
        }

        int succeededCount = (int) outcomes.values().stream()
                .filter(status -> status == FederatedStoreWriteStatus.SUCCEEDED)
                .count();
        trace("vector.federated.write.outcomes", outcomes.toString());
        trace("vector.federated.write.succeededCount", succeededCount);
        trace("vector.federated.write.unfinishedCount", unfinishedCount);
        trace("vector.federated.write.unfinishedReason", unfinishedCount > 0 ? "worker_unfinished" : "none");
        if (callerInterrupted) {
            trace("vector.federated.write.interrupted", true);
        }
        return new FederatedWriteResult(outcomes, succeededCount);
    }

    @Override
    public EmbeddingSearchResult<TextSegment> search(EmbeddingSearchRequest req) {
        Object observations = TraceStore.get("vector.federated.zeroCacheObservations");
        AtomicBoolean cacheableZero = searchObservation(req);
        Embedding q = (req == null ? null : req.queryEmbedding());
        if (q == null || q.vector() == null || q.vector().length == 0) {
            if (cacheableZero != null) cacheableZero.set(false);
            log.warn("FederatedEmbeddingStore.search called with empty embedding; skipping all stores");
            return new EmbeddingSearchResult<>(Collections.emptyList());
        }
        if (isAllZeroVector(q.vector())) {
            if (cacheableZero != null) cacheableZero.set(false);
            log.warn("FederatedEmbeddingStore.search called with all-zero embedding; skipping all stores");
            return new EmbeddingSearchResult<>(Collections.emptyList());
        }
        String topic = extractTopicFromFilter(req.filter()).orElse("default");
        String topicTrace = safeTopic(topic);

        Map<String, Double> configuredWeights = routing.weightsFor(topic);
        Map<String, Double> weights = weightsMatchingStores(configuredWeights);
        Set<String> unmatchedWeightKeys = unmatchedWeightKeys(configuredWeights);
        if (!unmatchedWeightKeys.isEmpty()) {
            log.warn("[AWX2AF2][vector][route] unmatched vector.routing weight keys topic={} keys={} stores={}",
                    topicTrace, safeStoreIds(unmatchedWeightKeys), safeStoreIds(stores.stream().map(NamedStore::id).toList()));
            trace("vector.federated.unmatchedWeightKeys", safeStoreIds(unmatchedWeightKeys).toString());
        }
        int k = Math.max(1, req.maxResults());
        Map<String, Integer> split = allocateK(weights, k, routing.minPerStore());
        long selectedStores = stores.stream().filter(ns -> split.getOrDefault(ns.id(), 0) > 0).count();
        int successfulStores = 0;
        long deadlineNanos = deadlineAfterMillis(searchTimeoutMs);
        ExecutorCompletionService<SearchWorkerResult> completions = new ExecutorCompletionService<>(pool);
        List<SearchTask> tasks = new ArrayList<>();
        Map<Future<SearchWorkerResult>, SearchTask> tasksByFuture = new IdentityHashMap<>();
        List<EmbeddingMatch<TextSegment>> merged = new ArrayList<>();
        List<StoreMatch> storeMatches = new ArrayList<>();
        List<String> diagnostics = new ArrayList<>();
        int unfinishedCount = 0;
        boolean callerInterrupted = false;
        long completionCutoffNanos = deadlineNanos;

        List<PendingStore> pendingBusy = new ArrayList<>();

        for (NamedStore ns : stores) {
            int ki = split.getOrDefault(ns.id(), 0);
            if (ki <= 0) continue;
            if (remainingNanos(deadlineNanos) <= 0L) {
                diagnostics.add(safeStoreId(ns.id()) + ":deadline_exceeded:k=" + ki);
                continue;
            }
            StoreAdmission admission = storeAdmissions.get(ns);
            if (admission == null) {
                unfinishedCount++;
                diagnostics.add(safeStoreId(ns.id()) + ":worker_unfinished:k=" + ki);
                continue;
            }
            if (admission.semaphore.tryAcquire()) {
                submitStoreSearchTask(ns, ki, req, observations, cacheableZero,
                        completions, tasks, tasksByFuture, diagnostics, new WorkerLease(admission));
            } else if (admission.timedOutWorkers.get() > 0) {
                unfinishedCount++;
                diagnostics.add(safeStoreId(ns.id()) + ":worker_unfinished:k=" + ki);
            } else {
                pendingBusy.add(new PendingStore(ns, ki));
            }
        }

        while (!callerInterrupted && !pendingBusy.isEmpty()) {
            Iterator<PendingStore> it = pendingBusy.iterator();
            while (it.hasNext()) {
                PendingStore ps = it.next();
                StoreAdmission adm = storeAdmissions.get(ps.store());
                if (adm != null && adm.semaphore.tryAcquire()) {
                    it.remove();
                    submitStoreSearchTask(ps.store(), ps.requestedK(), req, observations, cacheableZero,
                            completions, tasks, tasksByFuture, diagnostics, new WorkerLease(adm));
                } else if (adm == null || adm.timedOutWorkers.get() > 0) {
                    it.remove();
                    unfinishedCount++;
                    diagnostics.add(safeStoreId(ps.store().id()) + ":worker_unfinished:k=" + ps.requestedK());
                }
            }
            if (pendingBusy.isEmpty()) {
                break;
            }
            long rem = remainingNanos(deadlineNanos);
            if (rem <= 0L) {
                for (PendingStore ps : pendingBusy) {
                    unfinishedCount++;
                    diagnostics.add(safeStoreId(ps.store().id()) + ":worker_unfinished:k=" + ps.requestedK());
                }
                pendingBusy.clear();
                break;
            }
            PendingStore head = pendingBusy.get(0);
            StoreAdmission headAdm = storeAdmissions.get(head.store());
            long stepNanos = pendingBusy.size() == 1
                    ? Math.min(rem, TimeUnit.MILLISECONDS.toNanos(10L))
                    : Math.min(rem, TimeUnit.MILLISECONDS.toNanos(5L));
            try {
                if (headAdm != null && headAdm.semaphore.tryAcquire(stepNanos, TimeUnit.NANOSECONDS)) {
                    pendingBusy.remove(0);
                    submitStoreSearchTask(head.store(), head.requestedK(), req, observations, cacheableZero,
                            completions, tasks, tasksByFuture, diagnostics, new WorkerLease(headAdm));
                } else if (pendingBusy.size() > 1) {
                    pendingBusy.add(pendingBusy.remove(0));
                }
            } catch (InterruptedException interrupted) {
                completionCutoffNanos = System.nanoTime();
                Thread.currentThread().interrupt();
                callerInterrupted = true;
                break;
            }
        }

        Set<Future<SearchWorkerResult>> collected = Collections.newSetFromMap(new IdentityHashMap<>());
        while (!callerInterrupted && collected.size() < tasks.size()) {
            long remaining = remainingNanos(deadlineNanos);
            if (remaining <= 0L) {
                break;
            }
            Future<SearchWorkerResult> completedFuture;
            try {
                completedFuture = completions.poll(remaining, TimeUnit.NANOSECONDS);
            } catch (InterruptedException interrupted) {
                completionCutoffNanos = System.nanoTime();
                Thread.currentThread().interrupt();
                callerInterrupted = true;
                break;
            }
            if (completedFuture == null) {
                break;
            }
            collected.add(completedFuture);
            SearchTask task = tasksByFuture.get(completedFuture);
            try {
                SearchWorkerResult completed = completedFuture.get();
                if (completed.completedNanos() - deadlineNanos <= 0L) {
                    if (appendSearchResult(task, completed, merged, storeMatches, diagnostics)) successfulStores++;
                }
            } catch (InterruptedException interrupted) {
                completionCutoffNanos = System.nanoTime();
                Thread.currentThread().interrupt();
                callerInterrupted = true;
                break;
            } catch (CancellationException cancelled) {
                diagnostics.add(safeStoreId(task.storeId()) + ":deadline_exceeded:k=" + task.requestedK());
            } catch (ExecutionException failed) {
                diagnostics.add(safeStoreId(task.storeId()) + ":error:worker_failed");
                log.warn("[AWX2AF2][vector][store-error] store={} requestedK={} errorType={}",
                        safeStoreId(task.storeId()), task.requestedK(), "worker_failed");
            }
        }

        for (SearchTask task : tasks) {
            if (collected.contains(task.future())) {
                continue;
            }
            if (task.future().isDone() && !task.future().isCancelled()) {
                try {
                    SearchWorkerResult completed = task.future().get();
                    if (completed.completedNanos() - completionCutoffNanos <= 0L) {
                        if (appendSearchResult(task, completed, merged, storeMatches, diagnostics)) successfulStores++;
                        continue;
                    }
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    callerInterrupted = true;
                } catch (ExecutionException | CancellationException ignored) {
                    logSuppressed("search.collect", ignored);
                }
            }
            boolean workerUnfinished = cancelWithoutInterrupt(task.lease(), task.future());
            if (workerUnfinished) {
                unfinishedCount++;
                diagnostics.add(safeStoreId(task.storeId()) + ":worker_unfinished:k=" + task.requestedK());
            } else {
                diagnostics.add(safeStoreId(task.storeId()) + ":deadline_exceeded:k=" + task.requestedK());
            }
            if (!callerInterrupted) {
                recordTimeoutCancellation(task.storeId(), task.requestedK());
                log.warn("[AWX2AF2][vector][timeout] store={} requestedK={} timeoutMs={}",
                        safeStoreId(task.storeId()), task.requestedK(), searchTimeoutMs);
            }
        }
        if (callerInterrupted) {
            diagnostics.add("interrupted:cancelMode=no_interrupt");
        }
        trace("vector.federated.topic", topicTrace);
        trace("vector.federated.split", safeSplit(split).toString());
        trace("vector.federated.diagnostics", diagnostics.toString());
        trace("vector.federated.timeoutMs", searchTimeoutMs);
        trace("vector.federated.search.unfinishedCount", unfinishedCount);
        trace("vector.federated.search.unfinishedReason", unfinishedCount > 0 ? "worker_unfinished" : "none");
        if (cacheableZero != null && (callerInterrupted || successfulStores != selectedStores)) cacheableZero.set(false);
        if (merged.isEmpty()) {
            // MERGE_HOOK:PROJ_AGENT::FEDERATED_ROUTE_LABEL
            // Normalised log line used by GPU/RAG diagnostics; keep shape stable.
            log.info("ROUTE_LABEL topic={} weights={} split={} k={} stores={} diagnostics={}",
                    topicTrace, safeSplit(weights), safeSplit(split), k,
                    safeStoreIds(stores.stream().map(NamedStore::id).toList()), diagnostics);
            log.info("[AWX2AF2][vector][zero-results] topic={} returnedCount=0 stores={} split={} diagnostics={}",
                    topicTrace,
                    safeStoreIds(stores.stream().map(NamedStore::id).toList()), safeSplit(split), diagnostics);
            return new EmbeddingSearchResult<>(Collections.emptyList());
        }

        Map<String, List<Double>> scoresByStore = new LinkedHashMap<>();
        for (StoreMatch sm : storeMatches) {
            double score = sm.match().score();
            if (Double.isFinite(score)) {
                scoresByStore.computeIfAbsent(sm.storeId(), ignored -> new ArrayList<>()).add(score);
            }
        }
        Map<String, double[]> minMaxByStore = new LinkedHashMap<>();
        Set<String> unitCalibratedStores = new HashSet<>();
        for (Map.Entry<String, List<Double>> entry : scoresByStore.entrySet()) {
            List<Double> values = entry.getValue();
            double sMin = Double.POSITIVE_INFINITY;
            double sMax = Double.NEGATIVE_INFINITY;
            boolean allInUnit = !values.isEmpty();
            for (double v : values) {
                if (v < 0.0d || v > 1.0d) {
                    allInUnit = false;
                }
                if (v < sMin) sMin = v;
                if (v > sMax) sMax = v;
            }
            if (allInUnit) {
                unitCalibratedStores.add(entry.getKey());
            } else if (!values.isEmpty()) {
                minMaxByStore.put(entry.getKey(), new double[] { sMin, sMax });
            }
        }
        boolean allUnitCalibrated = !scoresByStore.isEmpty() && unitCalibratedStores.size() == scoresByStore.size();
        trace("vector.federated.scoreCalibration", allUnitCalibrated ? "preserved_unit_range" : "per_store_minmax");

        // A completion queue orders workers by latency. Restore the configured
        // store order before resolving equal-score duplicates and ranking ties.
        if (scoresByStore.size() > 1) {
            Map<String, Integer> storeOrder = new HashMap<>();
            for (int i = 0; i < stores.size(); i++) {
                storeOrder.putIfAbsent(stores.get(i).id(), i);
            }
            storeMatches.sort(Comparator.comparingInt(sm -> storeOrder.get(sm.storeId())));
        }
        Map<SearchKey, EmbeddingMatch<TextSegment>> dedup = new LinkedHashMap<>();
        for (StoreMatch sm : storeMatches) {
            EmbeddingMatch<TextSegment> m = sm.match();
            double raw = m.score();
            if (!Double.isFinite(raw)) {
                continue;
            }
            double norm;
            if (unitCalibratedStores.contains(sm.storeId())) {
                norm = raw;
            } else {
                double[] bounds = minMaxByStore.get(sm.storeId());
                if (bounds != null && bounds[1] > bounds[0]) {
                    norm = (raw - bounds[0]) / (bounds[1] - bounds[0]);
                } else {
                    norm = Math.max(0.0d, Math.min(1.0d, raw));
                }
            }
            SearchKey key = keyOf(m.embedded());
            EmbeddingMatch<TextSegment> prev = dedup.get(key);
            if (prev == null || norm > prev.score()) {
                dedup.put(key, new EmbeddingMatch<>(norm, m.embeddingId(), m.embedding(), m.embedded()));
            }
        }
        List<EmbeddingMatch<TextSegment>> sorted = dedup.values().stream()
                .sorted(Comparator.comparingDouble(EmbeddingMatch<TextSegment>::score).reversed())
                .limit(k)
                .collect(Collectors.toList());
        return new EmbeddingSearchResult<>(sorted);
    }

    private void recordTimeoutCancellation(String storeId, int requestedK) {
        try {
            TraceStore.put("vector.federated.cancelMode", "no_interrupt");
            TraceStore.put("vector.federated.timeout", true);
            TraceStore.inc("vector.federated.timeout.count");
            TraceStore.append("vector.federated.timeout.events", Map.of(
                    "store", safeStoreId(storeId),
                    "requestedK", Math.max(0, requestedK),
                    "timeoutMs", searchTimeoutMs,
                    "cancelMode", "no_interrupt"));
        } catch (Throwable ignore) {
            log.debug("[AWX2AF2][vector][timeout] timeout breadcrumb suppressed store={}",
                    safeStoreId(storeId));
        }
    }

    private static Map<NamedStore, StoreAdmission> newStoreAdmissions(List<NamedStore> stores) {
        Map<NamedStore, StoreAdmission> admissions = new ConcurrentHashMap<>();
        if (stores != null) {
            for (NamedStore store : stores) {
                admissions.putIfAbsent(store, new StoreAdmission());
            }
        }
        return Collections.unmodifiableMap(admissions);
    }

    private record PendingStore(NamedStore store, int requestedK) {
    }

    private void submitStoreSearchTask(
            NamedStore ns,
            int ki,
            EmbeddingSearchRequest req,
            Object observations,
            AtomicBoolean cacheableZero,
            ExecutorCompletionService<SearchWorkerResult> completions,
            List<SearchTask> tasks,
            Map<Future<SearchWorkerResult>, SearchTask> tasksByFuture,
            List<String> diagnostics,
            WorkerLease lease) {
        EmbeddingSearchRequest subReq = EmbeddingSearchRequest.builder()
                .queryEmbedding(req.queryEmbedding())
                .maxResults(ki)
                .minScore(req.minScore())
                .filter(req.filter())
                .build();
        long started = System.nanoTime();
        try {
            Future<SearchWorkerResult> future = completions.submit(() -> {
                if (!lease.begin()) {
                    return new SearchWorkerResult(null, System.nanoTime(), false);
                }
                Runnable closeObservation = null;
                try {
                    AtomicBoolean childObservation = null;
                    if (observations instanceof SearchObservations scoped) {
                        closeObservation = scoped.link(cacheableZero, subReq);
                        childObservation = scoped.apply(subReq);
                    }
                    EmbeddingSearchResult<TextSegment> result;
                    try {
                        result = ns.store().search(subReq);
                    } catch (Exception e) {
                        log.warn("Federated search fail-soft on store {}. errorHash={} errorLength={}",
                                safeStoreId(ns.id()), SafeRedactor.hashValue(messageOf(e)), messageLength(e));
                        throw e;
                    }
                    return new SearchWorkerResult(result, System.nanoTime(),
                            childObservation != null && !childObservation.get());
                } finally {
                    try { if (closeObservation != null) closeObservation.run(); }
                    finally { lease.finish(); }
                }
            });
            SearchTask task = new SearchTask(ns.id(), ki, started, lease, future);
            tasks.add(task);
            tasksByFuture.put(future, task);
        } catch (RejectedExecutionException rejected) {
            lease.cancelBeforeStart();
            diagnostics.add(safeStoreId(ns.id()) + ":error:executor_rejected");
            log.warn("[AWX2AF2][vector][store-error] store={} requestedK={} errorType={}",
                    safeStoreId(ns.id()), ki, "executor_rejected");
        }
    }

    private WorkerLease tryAcquireWriteWorkerLease(NamedStore store) {
        StoreAdmission admission = storeAdmissions.get(store);
        if (admission == null || !admission.semaphore.tryAcquire()) {
            return null;
        }
        return new WorkerLease(admission);
    }

    private static long deadlineAfterMillis(long timeoutMs) {
        long maxMs = TimeUnit.NANOSECONDS.toMillis(Long.MAX_VALUE / 4L);
        long boundedMs = Math.max(1L, Math.min(timeoutMs, maxMs));
        return System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(boundedMs);
    }

    private static long remainingNanos(long deadlineNanos) {
        return Math.max(0L, deadlineNanos - System.nanoTime());
    }

    private static <T> List<T> stableList(List<T> values) {
        if (values == null) {
            return null;
        }
        return Collections.unmodifiableList(new ArrayList<>(values));
    }

    private static boolean cancelWithoutInterrupt(WorkerLease lease, Future<?> future) {
        boolean cancelledBeforeStart = lease.cancelBeforeStart();
        try {
            future.cancel(false);
        } catch (RuntimeException ignored) {
            logSuppressed("future.cancel", ignored);
        }
        if (!cancelledBeforeStart && lease.isRunning()) {
            lease.markTimedOutRunning();
            return true;
        }
        return false;
    }

    private boolean appendSearchResult(SearchTask task,
                                    SearchWorkerResult completed,
                                    List<EmbeddingMatch<TextSegment>> merged,
                                    List<StoreMatch> storeMatches,
                                    List<String> diagnostics) {
        EmbeddingSearchResult<TextSegment> result = completed.result();
        long tookMs = elapsedMs(task.startedNanos());
        int returned = (result == null || result.matches() == null) ? 0 : result.matches().size();
        boolean valid = result != null && result.matches() != null;
        String status = !valid ? ":error:empty_response:k="
                : completed.failureObserved()
                    ? (returned > 0 ? ":degraded:observed_failure:k=" : ":error:observed_failure:k=")
                    : ":ok:k=";
        diagnostics.add(safeStoreId(task.storeId()) + status + task.requestedK()
                + ":returned=" + returned + ":tookMs=" + tookMs);
        if (valid) {
            merged.addAll(result.matches());
            for (EmbeddingMatch<TextSegment> match : result.matches()) {
                if (match != null) {
                    storeMatches.add(new StoreMatch(task.storeId(), match));
                }
            }
        }
        return valid && !completed.failureObserved();
    }

    private FederatedStoreWriteStatus writeToStore(
            NamedStore ns,
            List<String> ids,
            List<dev.langchain4j.data.embedding.Embedding> embeddings,
            List<TextSegment> segments, Map<String, List<WriteTarget>> receiptTargets) {
        try {
            if (receiptTargets == null) ns.store().addAll(ids, embeddings, segments);
            else receiptTargets.put(ns.id(), writeWithReceipt(ns.store(), ids, embeddings, segments));
            return FederatedStoreWriteStatus.SUCCEEDED;
        } catch (dev.langchain4j.exception.UnsupportedFeatureException uf) {
            log.debug("Federated addAll unsupported ids path store={}", safeStoreId(ns.id()));
            // Anonymous writes cannot satisfy the caller-owned ID contract.
            return FederatedStoreWriteStatus.FAILED;
        } catch (Exception e) {
            log.warn("Federated addAll failed on store {}. errorHash={} errorLength={}",
                    safeStoreId(ns.id()), SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return receiptTargets != null && commitTimeout(e)
                    ? FederatedStoreWriteStatus.UNKNOWN_COMMIT : FederatedStoreWriteStatus.FAILED;
        }
    }

    private record SearchTask(String storeId,
                              int requestedK,
                              long startedNanos,
                              WorkerLease lease,
                              Future<SearchWorkerResult> future) {
    }

    private record SearchWorkerResult(EmbeddingSearchResult<TextSegment> result,
                                      long completedNanos, boolean failureObserved) {
    }

    private record WriteTask(String storeId,
                             WorkerLease lease,
                             Future<WriteWorkerResult> future) {
    }

    private record WriteWorkerResult(FederatedStoreWriteStatus status,
                                     long completedNanos) {
    }

    private static final class WorkerLease {
        private enum State {
            PENDING,
            RUNNING,
            FINISHED,
            CANCELLED_BEFORE_START
        }

        private final StoreAdmission admission;
        private State state = State.PENDING;
        private boolean timedOutMarked = false;

        private WorkerLease(StoreAdmission admission) {
            this.admission = admission;
        }

        private synchronized boolean begin() {
            if (state != State.PENDING) {
                return false;
            }
            state = State.RUNNING;
            return true;
        }

        private synchronized void markTimedOutRunning() {
            if (state == State.RUNNING && !timedOutMarked) {
                timedOutMarked = true;
                admission.timedOutWorkers.incrementAndGet();
            }
        }

        private synchronized void finish() {
            if (state == State.RUNNING) {
                state = State.FINISHED;
                if (timedOutMarked) {
                    admission.timedOutWorkers.updateAndGet(cur -> Math.max(0, cur - 1));
                }
                admission.semaphore.release();
            }
        }

        private synchronized boolean cancelBeforeStart() {
            if (state != State.PENDING) {
                return false;
            }
            state = State.CANCELLED_BEFORE_START;
            admission.semaphore.release();
            return true;
        }

        private synchronized boolean isRunning() {
            return state == State.RUNNING;
        }
    }

    private Map<String, Double> weightsMatchingStores(Map<String, Double> configuredWeights) {
        if (configuredWeights == null || configuredWeights.isEmpty()) {
            return Collections.emptyMap();
        }
        Set<String> ids = stores.stream().map(NamedStore::id).collect(Collectors.toCollection(LinkedHashSet::new));
        Map<String, Double> out = new LinkedHashMap<>();
        for (Map.Entry<String, Double> e : configuredWeights.entrySet()) {
            if (e.getKey() != null && ids.contains(e.getKey())) {
                out.put(e.getKey(), e.getValue() == null ? 0.0d : e.getValue());
            }
        }
        return out;
    }

    private Set<String> unmatchedWeightKeys(Map<String, Double> configuredWeights) {
        if (configuredWeights == null || configuredWeights.isEmpty()) {
            return Collections.emptySet();
        }
        Set<String> ids = stores.stream().map(NamedStore::id).collect(Collectors.toSet());
        Set<String> out = new LinkedHashSet<>();
        for (String key : configuredWeights.keySet()) {
            if (key != null && !ids.contains(key)) {
                out.add(key);
            }
        }
        return out;
    }

    private Map<String, Integer> allocateK(Map<String, Double> weights, int k, int minPerStore) {
        Map<String, Integer> out = new LinkedHashMap<>();
        if (weights == null || weights.isEmpty()) {
            int each = Math.max(minPerStore, k / Math.max(1, stores.size()));
            int remainder = (int) Math.max(0L, (long) k - (long) each * stores.size());
            for (NamedStore ns : stores) {
                out.put(ns.id(), each + (remainder > 0 ? 1 : 0));
                if (remainder > 0) remainder--;
            }
        } else {
            double total = weights.values().stream().mapToDouble(Double::doubleValue).sum();
            int assigned = 0;
            for (NamedStore ns : stores) {
                double w = weights.getOrDefault(ns.id(), 0.0);
                int v = (int) Math.round(k * (total > 0 ? (w / total) : 0));
                out.put(ns.id(), v);
                assigned += v;
            }
            while (assigned < k) {
                String best = bestStoreByWeight(weights);
                out.put(best, out.getOrDefault(best, 0) + 1);
                assigned++;
            }
            while (assigned > k) {
                String worst = worstAllocatedStore(out, weights, 0);
                int cur = out.getOrDefault(worst, 0);
                if (cur > 0) {
                    out.put(worst, cur - 1);
                    assigned--;
                } else {
                    break;
                }
            }
        }
        if (minPerStore > 0) {
            int sum = out.values().stream().mapToInt(Integer::intValue).sum();
            for (NamedStore ns : stores) {
                out.put(ns.id(), Math.max(minPerStore, out.getOrDefault(ns.id(), 0)));
            }
            sum = out.values().stream().mapToInt(Integer::intValue).sum();
            while (sum > k) {
                String target = worstAllocatedStore(out, weights, minPerStore);
                int cur = out.getOrDefault(target, 0);
                if (cur > minPerStore) {
                    out.put(target, cur - 1);
                    sum--;
                } else {
                    Optional<String> alt = out.entrySet().stream().filter(e -> e.getValue() > minPerStore).map(Map.Entry::getKey).findFirst();
                    if (alt.isPresent()) {
                        out.put(alt.get(), out.get(alt.get()) - 1);
                        sum--;
                    } else {
                        break;
                    }
                }
            }
        }
        return out;
    }

    private String bestStoreByWeight(Map<String, Double> weights) {
        return stores.stream()
                .map(NamedStore::id)
                .max(Comparator.comparingDouble(id -> weights.getOrDefault(id, 0.0d)))
                .orElse(stores.isEmpty() ? "default" : stores.get(0).id());
    }

    private String worstAllocatedStore(Map<String, Integer> allocated, Map<String, Double> weights, int floor) {
        return stores.stream()
                .map(NamedStore::id)
                .filter(id -> allocated.getOrDefault(id, 0) > floor)
                .min(Comparator.comparingDouble(id -> weights.getOrDefault(id, 0.0d)))
                .orElse(stores.isEmpty() ? "default" : stores.get(0).id());
    }

    private record SearchKey(String text, String source) {}

    private static final Set<String> GENERIC_SOURCE_BUCKETS = Set.of(
            "kb", "memory", "legacy", "web", "attachment", "local_doc", "graph", "vector");

    private static SearchKey keyOf(TextSegment seg) {
        if (seg == null) return null;
        String text = seg.text();
        String source = "";
        try {
            if (seg.metadata() != null) {
                Map<String, Object> md = seg.metadata().toMap();
                if (md != null) {
                    for (String key : new String[] { "parent_doc_id", "doc_id", "url", "source_url", "document_url", "uri" }) {
                        Object raw = md.get(key);
                        if (raw != null) {
                            String candidate = String.valueOf(raw).trim();
                            if (!candidate.isEmpty()) {
                                source = candidate;
                                break;
                            }
                        }
                    }
                    if (source.isEmpty()) {
                        Object rawSrc = md.get("source");
                        String srcCandidate = rawSrc == null ? "" : String.valueOf(rawSrc).trim();
                        if (!srcCandidate.isEmpty()
                                && !GENERIC_SOURCE_BUCKETS.contains(srcCandidate.toLowerCase(Locale.ROOT))) {
                            source = srcCandidate;
                        } else {
                            for (String fallbackKey : new String[] { "chunk_id", "id" }) {
                                Object rawId = md.get(fallbackKey);
                                if (rawId != null) {
                                    String candidate = String.valueOf(rawId).trim();
                                    if (!candidate.isEmpty()) {
                                        source = candidate;
                                        break;
                                    }
                                }
                            }
                            if (source.isEmpty() && !srcCandidate.isEmpty()) {
                                source = srcCandidate;
                            }
                        }
                    }
                }
            }
        } catch (Exception ignored) {
            logSuppressed("dedup.metadata", ignored);
        }
        return new SearchKey(text, source);
    }

    private enum TopicState {
        NONE,
        PRESENT,
        AMBIGUOUS_OR_NEGATED
    }

    private record TopicEval(TopicState state, String topic, boolean recognizedAst) {
        static TopicEval none(boolean recognizedAst) {
            return new TopicEval(TopicState.NONE, null, recognizedAst);
        }
        static TopicEval present(String topic) {
            return new TopicEval(TopicState.PRESENT, topic, true);
        }
        static TopicEval ambiguous() {
            return new TopicEval(TopicState.AMBIGUOUS_OR_NEGATED, null, true);
        }
    }

    /**
     * Extracts the target routing {@code topic} via typed LangChain4j {@link Filter} AST
     * introspection, falling back to string matching only for unrecognized custom filters.
     */
    private Optional<String> extractTopicFromFilter(Filter filter) {
        if (filter == null) {
            return Optional.empty();
        }
        TopicEval eval = evalTopicAst(filter);
        if (eval.state() == TopicState.PRESENT && eval.topic() != null && !eval.topic().isBlank()) {
            return Optional.of(eval.topic());
        }
        if (eval.recognizedAst()) {
            return Optional.empty();
        }
        Matcher matcher = TOPIC_FILTER_TOSTRING_PATTERN.matcher(String.valueOf(filter));
        if (matcher.find()) {
            String value = matcher.group(1);
            if (value != null && !value.isBlank()) {
                return Optional.of(value);
            }
        }
        return Optional.empty();
    }

    private static TopicEval evalTopicAst(Filter filter) {
        if (filter == null) {
            return TopicEval.none(true);
        }
        if (filter instanceof IsEqualTo eq) {
            if ("topic".equals(eq.key()) && eq.comparisonValue() != null) {
                return TopicEval.present(String.valueOf(eq.comparisonValue()));
            }
            return TopicEval.none(true);
        }
        if (filter instanceof IsNotEqualTo ne) {
            return "topic".equals(ne.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsIn in) {
            return "topic".equals(in.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsNotIn nin) {
            return "topic".equals(nin.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof ContainsString cs) {
            return "topic".equals(cs.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsGreaterThan gt) {
            return "topic".equals(gt.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsGreaterThanOrEqualTo gte) {
            return "topic".equals(gte.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsLessThan lt) {
            return "topic".equals(lt.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof IsLessThanOrEqualTo lte) {
            return "topic".equals(lte.key()) ? TopicEval.ambiguous() : TopicEval.none(true);
        }
        if (filter instanceof Not notFilter) {
            TopicEval inner = evalTopicAst(notFilter.expression());
            if (inner.state() != TopicState.NONE) {
                return TopicEval.ambiguous();
            }
            return TopicEval.none(inner.recognizedAst());
        }
        if (filter instanceof And andFilter) {
            TopicEval left = evalTopicAst(andFilter.left());
            TopicEval right = evalTopicAst(andFilter.right());
            if (left.state() == TopicState.AMBIGUOUS_OR_NEGATED || right.state() == TopicState.AMBIGUOUS_OR_NEGATED) {
                return TopicEval.ambiguous();
            }
            if (left.state() == TopicState.PRESENT && right.state() == TopicState.PRESENT) {
                return Objects.equals(left.topic(), right.topic()) ? left : TopicEval.ambiguous();
            }
            if (left.state() == TopicState.PRESENT) {
                return left;
            }
            if (right.state() == TopicState.PRESENT) {
                return right;
            }
            return TopicEval.none(left.recognizedAst() && right.recognizedAst());
        }
        if (filter instanceof Or orFilter) {
            TopicEval left = evalTopicAst(orFilter.left());
            TopicEval right = evalTopicAst(orFilter.right());
            if (left.state() == TopicState.PRESENT && right.state() == TopicState.PRESENT
                    && Objects.equals(left.topic(), right.topic())) {
                return left;
            }
            if (left.state() == TopicState.NONE && right.state() == TopicState.NONE) {
                return TopicEval.none(left.recognizedAst() && right.recognizedAst());
            }
            return TopicEval.ambiguous();
        }
        return TopicEval.none(false);
    }

    private boolean isAllZeroVector(float[] v) {
        if (v == null || v.length == 0) {
            return true;
        }
        for (float x : v) {
            if (x != 0.0f) {
                return false;
            }
        }
        return true;
    }

    private static long elapsedMs(long startedNanos) {
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedNanos);
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }

    private static void logSuppressed(String stage, Throwable ignored) {
        if (log.isDebugEnabled()) {
            log.debug("[vector-federated] suppressed stage={}",
                    SafeRedactor.traceLabelOrFallback(stage, "unknown"));
        }
    }

    private static String safeTopic(String topic) {
        return SafeRedactor.traceLabelOrFallback(topic, "default");
    }

    private static String safeStoreId(String storeId) {
        return SafeRedactor.traceLabelOrFallback(storeId, "store");
    }

    private static List<String> safeStoreIds(Collection<String> storeIds) {
        if (storeIds == null || storeIds.isEmpty()) {
            return List.of();
        }
        return storeIds.stream().map(FederatedEmbeddingStore::safeStoreId).toList();
    }

    private static <N extends Number> Map<String, N> safeSplit(Map<String, N> split) {
        if (split == null || split.isEmpty()) {
            return Collections.emptyMap();
        }
        Map<String, N> out = new LinkedHashMap<>();
        for (Map.Entry<String, N> entry : split.entrySet()) {
            if (entry == null) {
                continue;
            }
            out.put(safeStoreId(entry.getKey()), entry.getValue());
        }
        return out;
    }

    private static void trace(String key, Object value) {
        try {
            TraceStore.put(key, value);
        } catch (Exception ignore) {
            logSuppressed("trace.put", ignore);
        }
    }
}
