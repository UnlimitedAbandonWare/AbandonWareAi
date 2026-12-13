package com.example.lms.service.rag;

import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import dev.langchain4j.store.embedding.filter.Filter;
import dev.langchain4j.store.embedding.filter.comparison.*;
import dev.langchain4j.store.embedding.filter.logical.*;
import static dev.langchain4j.store.embedding.filter.MetadataFilterBuilder.metadataKey;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.rag.query.Query;
import com.example.lms.llm.NoopEmbeddingModel;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.infra.resilience.SidRotationAdvisor;
import com.example.lms.search.TraceStore;
import com.example.lms.service.VectorMetaKeys;
import com.example.lms.service.scope.ScopeHeuristics;
import com.example.lms.service.vector.VectorSidService;
import com.example.lms.service.EmbeddingStoreManager;
import com.example.lms.service.guard.VectorPoisonGuard;
import com.example.lms.service.guard.VectorQualityGuard;
import com.example.lms.trace.SafeRedactor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import jakarta.annotation.PostConstruct;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.infra.exec.ContextPropagation;
import jakarta.annotation.PreDestroy;
import java.math.BigDecimal;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.FutureTask;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;

@Service
public class LangChainRAGService {
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.example.lms.service.rag.graph.GeneralGraphVectorGate generalGraphVectorGate;

    private static final Logger log = LoggerFactory.getLogger(LangChainRAGService.class);

    // 다른 서비스(ChatService, HybridRetriever 등)에서 참조하는 상수 정의
    public static final String META_SID = "sid";
    // MERGE_HOOK:PROJ_AGENT::GLOBAL_SID_PUBLIC_V1
    public static final String GLOBAL_SID = "__PRIVATE__";
    public static final double DEFAULT_VECTOR_MIN_SCORE = 0.6;

    private final EmbeddingModel embeddingModel;
    private final EmbeddingStore<TextSegment> embeddingStore;

    // Separate from whole-request pools: waiting RAG workers must not occupy vector slots.
    // No queue or caller-runs policy; a stuck provider can occupy at most four slots.
    private final ThreadPoolExecutor vectorBudgetExecutor = new ThreadPoolExecutor(
            0, 4, 30L, TimeUnit.SECONDS, new SynchronousQueue<>(), task -> {
                Thread worker = new Thread(task, "rag-vector-budget");
                worker.setDaemon(true);
                return worker;
            }, new ThreadPoolExecutor.AbortPolicy());

    @PreDestroy
    void shutdownVectorBudgetExecutor() {
        vectorBudgetExecutor.shutdownNow();
    }

    // lazy bootstrap: 검색 결과가 비었을 때만 1회 세션 메모리 적재
    @Autowired(required = false)
    private EmbeddingStoreManager embeddingStoreManager;

    @Autowired(required = false)
    private VectorPoisonGuard vectorPoisonGuard;


    @Autowired(required = false)
    private VectorQualityGuard vectorQualityGuard;
    @Autowired(required = false)
    private VectorSidService vectorSidService;

    @Autowired(required = false)
    private NightmareBreaker nightmareBreaker;

    @Autowired(required = false)
    private SidRotationAdvisor sidRotationAdvisor;

    @Value("${vector.bootstrap.on-empty.enabled:true}")
    private boolean bootstrapOnEmptyEnabled;

    @Value("${vector.bootstrap.on-empty.limit:200}")
    private int bootstrapOnEmptyLimit;

    // [PATCH] Retrieval doc_type 필터 (fail-soft)
    @Value("${vector.retrieval.docTypeFilter.enabled:true}")
    private boolean docTypeFilterEnabled;

    @Value("${vector.retrieval.docTypeFilter.allowed:KB,MEMORY,LEGACY}")
    private String docTypeAllowedCsv;

    @Value("${vector.retrieval.docTypeFilter.minMatches:2}")
    private int docTypeFilterMinMatches;

    @Value("${vector.retrieval.scopeFilter.enabled:false}")
    private boolean scopeFilterEnabled;

    @Value("${vector.retrieval.scopeFilter.minMatches:1}")
    private int scopeFilterMinMatches;

    // nova.retrieval.vector.* ??per-turn parallel fan-out + budget + zero-result dedup.
    @Value("${nova.retrieval.vector.parallel.enabled:true}")
    private boolean vectorParallelEnabled;

    @Value("${nova.retrieval.vector.budget-ms:800}")
    private long vectorBudgetMs;

    @Value("${nova.retrieval.vector.zero-dedup-ms:30000}")
    private long vectorZeroDedupMs;

    @Value("${vector.retrieval.max-chunks-per-doc:2}")
    private int maxChunksPerDoc = 2;

    @Autowired(required = false)
    private RetrievalQueryEmbedding retrievalQueryEmbedding;

    private final ConcurrentHashMap<String, Long> vectorZeroDedup = new ConcurrentHashMap<>();

    public LangChainRAGService(EmbeddingModel em, EmbeddingStore<TextSegment> es) {
        this.embeddingModel = em;
        this.embeddingStore = es;
    }

    private Embedding embedRetrievalQuery(String query) {
        return retrievalQueryEmbedding == null ? embeddingModel.embed(query).content()
                : retrievalQueryEmbedding.forRetrieval(embeddingModel, query);
    }

    @PostConstruct
    public void logVectorState() {
        try {
            log.info("[RAG] EmbeddingStore initialized: {}", embeddingStore.getClass().getSimpleName());
            log.info("[RAG] EmbeddingModel type: {}", embeddingModel.getClass().getSimpleName());
        } catch (Exception e) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "logVectorState");
            log.warn("[AWX][rag][vector] logVectorState failed failureReason={} errorType={}", "vector-state-error", SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"));
        }
    }

    private String activeGlobalSid() {
        try {
            if (vectorSidService == null) return GLOBAL_SID;
            String s = vectorSidService.resolveActiveSid(GLOBAL_SID);
            return (s == null || s.isBlank()) ? GLOBAL_SID : s.trim();
        } catch (Exception ignore) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "activeGlobalSid");
            TraceStore.put("vector.retrieval.activeGlobalSid.suppressed", true);
            TraceStore.put("vector.retrieval.activeGlobalSid.errorType",
                    SafeRedactor.traceLabelOrFallback(ignore.getClass().getSimpleName(), "unknown"));
            return GLOBAL_SID;
        }
    }

    private static void traceVectorRetrievalStart(int requestedTopK, int poolK, double minScore) {
        try {
            TraceStore.put("vector.retrieval.requestedTopK", Math.max(0, requestedTopK));
            TraceStore.put("vector.retrieval.poolK", Math.max(0, poolK));
            TraceStore.put("vector.retrieval.minScore", minScore);
            TraceStore.put("vector.retrieval.scopeFilterRelaxed", false);
            TraceStore.put("vector.retrieval.docTypeFilterRelaxed", false);
        } catch (Throwable ignore) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "traceVectorRetrievalStart");
            // fail-soft diagnostics only
        }
    }

    private static void traceVectorRetrievalResult(int rawMatchCount,
                                                   int keptCount,
                                                   String emptyReason,
                                                   String failureClass) {
        try {
            TraceStore.put("vector.retrieval.rawMatchCount", Math.max(0, rawMatchCount));
            TraceStore.put("vector.retrieval.keptCount", Math.max(0, keptCount));
            if (emptyReason != null && !emptyReason.isBlank()) {
                TraceStore.put("vector.retrieval.emptyReason", SafeRedactor.traceLabelOrFallback(emptyReason, "unknown"));
            }
            if (failureClass != null && !failureClass.isBlank()) {
                TraceStore.put("vector.retrieval.failureClass", failureClass);
            }
        } catch (Throwable ignore) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "traceVectorRetrievalResult");
            // fail-soft diagnostics only
        }
    }

    // One execution identity per retrieval, shared explicitly with its parallel store calls.
    private static final class VectorRetrievalObservation {
        final String executionId = java.util.UUID.randomUUID().toString();
        final Map<String, Object> ownerContext = TraceStore.context();
        final Map<String, Object> binding;
        VectorRetrievalObservation() {
            Object ownerId = ownerContext.computeIfAbsent("vector.retrieval.ownerId",
                    ignored -> java.util.UUID.randomUUID().toString());
            Map<String, Object> values = new java.util.LinkedHashMap<>();
            if (ownerId instanceof String id && id.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")) values.put("ownerId", id);
            Object requestId = ownerContext.get("requestId");
            if (!(requestId instanceof String id) || id.isBlank()) requestId = ownerContext.get("x-request-id");
            if (requestId instanceof String id && !id.isBlank()) values.put("requestIdHash", SafeRedactor.hashValue(id));
            if (ownerContext.get("retrievalExecutionId") instanceof String id && !id.isBlank())
                values.put("retrievalExecutionIdHash", SafeRedactor.hashValue(id));
            binding = Map.copyOf(values);
            // Registration belongs to the captured request map, even after its scoped retrieval ID is restored.
            ownerContext.compute("vector.retrieval.bindings.v1", (key, existing) -> {
                Map<String, Object> bindings = new java.util.LinkedHashMap<>();
                if (existing instanceof Map<?, ?> prior) prior.forEach((id, value) -> {
                    if (id instanceof String text && value != null && bindings.size() < 32) bindings.put(text, value);
                });
                if (bindings.size() < 32) bindings.put(executionId, binding);
                return Map.copyOf(bindings);
            });
        }
        final java.util.concurrent.atomic.AtomicInteger attempts = new java.util.concurrent.atomic.AtomicInteger();
        final java.util.concurrent.atomic.AtomicInteger responses = new java.util.concurrent.atomic.AtomicInteger();
        final java.util.concurrent.atomic.AtomicInteger errors = new java.util.concurrent.atomic.AtomicInteger();
        volatile boolean unconfirmed;
        void finish(int raw, int kept, String failureClass, String skipReason) {
            int attempted = attempts.get(), received = responses.get();
            String outcome = attempted == 0 ? "NOT_RUN"
                    : errors.get() > 0 && received == 0 ? "ERROR"
                    : unconfirmed || received != attempted || errors.get() > 0 || !"none".equals(failureClass) ? "UNKNOWN"
                    : kept > 0 ? "OK" : raw > 0 ? "FILTER_ZERO" : "ZERO";
            Map<String, Object> row = new java.util.LinkedHashMap<>(binding);
            row.put("executionId", executionId);
            row.put("outcome", outcome);
            row.put("storeAttempts", attempted);
            row.put("storeResponses", received);
            if ("NOT_RUN".equals(outcome) && skipReason != null) row.put("skipReason", skipReason);
            if (java.util.Set.of("OK", "ZERO", "FILTER_ZERO").contains(outcome)) {
                row.put("rawMatchCount", Math.max(0, raw));
                row.put("keptCount", Math.max(0, kept));
            }
            // Finish into the original owner; a late caller's current ThreadLocal must not receive this row.
            ownerContext.compute("vector.retrieval.executions.v1", (key, existing) -> {
                List<Object> rows = new ArrayList<>();
                if (existing instanceof List<?> prior) rows.addAll(prior);
                if (rows.size() >= 32) rows.remove(0);
                rows.add(Map.copyOf(row));
                return List.copyOf(rows);
            });
        }
    }

    /** Records the workflow's decision before a vector retriever was acquired. */
    public static void observeVectorSkip(String reason) {
        new VectorRetrievalObservation().finish(0, 0, "none", reason);
    }

    private EmbeddingSearchResult<TextSegment> observedVectorSearch(
            EmbeddingSearchRequest request, VectorRetrievalObservation observation) {
        observation.attempts.incrementAndGet();
        try {
            EmbeddingSearchResult<TextSegment> result = embeddingStore.search(request);
            if (result != null && result.matches() != null) observation.responses.incrementAndGet();
            return result;
        } catch (RuntimeException failure) {
            observation.errors.incrementAndGet();
            throw failure;
        }
    }

    private static void traceVectorRetrievalResult(VectorRetrievalObservation observation,
            int raw, int kept, String emptyReason, String failureClass) {
        traceVectorRetrievalResult(raw, kept, emptyReason, failureClass);
        String skipReason = switch (failureClass) {
            case "provider_disabled" -> "rag_disabled";
            case "budget" -> "request_budget_low";
            default -> null;
        };
        observation.finish(raw, kept, failureClass, skipReason);
    }

    private static void traceVectorFilterRelaxed(String key) {
        try {
            TraceStore.put(key, true);
            if ("vector.scopeFilter.relaxed".equals(key)) {
                TraceStore.put("vector.retrieval.scopeFilterRelaxed", true);
            } else if ("vector.docTypeFilter.relaxed".equals(key)) {
                TraceStore.put("vector.retrieval.docTypeFilterRelaxed", true);
            }
        } catch (Throwable ignore) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "traceVectorFilterRelaxed");
            // fail-soft diagnostics only
        }
    }


    /**
     * HybridRetriever 등 다른 컴포넌트와의 호환성을 위해 ContentRetriever 변환 제공.
     * 1.0.1 버전의 표준 구현체인 EmbeddingStoreContentRetriever를 사용합니다.
     */
    public ContentRetriever asContentRetriever(String indexName) {
        return this::retrieveWithinVectorBudget;
    }

    private List<Content> retrieveWithinVectorBudget(Query query) {
        if (query == null || query.text() == null || query.text().isBlank() || embeddingModel instanceof NoopEmbeddingModel) {
            return vectorRetriever(null).retrieve(query);
        }
        Long requestedMs = vectorBudgetMillis(QueryUtils.metadata(query).get("vecBudgetMs"));
        TimeBudget requestBudget = TimeBudgetContext.get();
        if (requestedMs == null && requestBudget == null) return vectorRetriever(null).retrieve(query);
        if (requestedMs != null && requestedMs < 0) {
            traceVectorBudget("invalid_budget", null, false);
            return List.of();
        }
        long allowedMs = requestedMs == null ? Long.MAX_VALUE : requestedMs;
        if (requestBudget != null) allowedMs = requestBudget.capWaitMillis(allowedMs);
        if (allowedMs <= 0) {
            traceVectorBudget("deadline_exhausted", null, false);
            return List.of();
        }
        TimeBudget stageBudget = requestBudget == null
                ? new TimeBudget(allowedMs)
                : requestBudget.cappedTo(allowedMs);
        VectorCall call = new VectorCall(stageBudget);
        FutureTask<List<Content>> future;
        try {
            future = new FutureTask<>(ContextPropagation.wrapCallable(() -> {
                call.started.set(true);
                TimeBudget previous = TimeBudgetContext.get();
                TimeBudgetContext.set(call.budget);
                try { return vectorRetriever(call).retrieve(query); }
                finally {
                    if (previous == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previous);
                    call.finished.set(true);
                }
            })) {
                @Override protected void done() {
                    synchronized (call) { call.notifyAll(); }
                }
            };
            vectorBudgetExecutor.execute(future);
        } catch (RejectedExecutionException rejected) {
            traceVectorBudget(vectorBudgetExecutor.isShutdown() ? "executor_shutdown" : "executor_saturated", call, false);
            return List.of();
        }
        try {
            synchronized (call) {
                while (!future.isDone()) {
                    long waitNanos = TimeUnit.MILLISECONDS.toNanos(call.budget.remainingMillis());
                    if (call.inlineStrictDeadlineNanos != Long.MAX_VALUE) {
                        waitNanos = Math.min(waitNanos, call.inlineStrictDeadlineNanos - System.nanoTime());
                    }
                    if (waitNanos <= 0L) throw new TimeoutException("vector_budget_exhausted");
                    TimeUnit.NANOSECONDS.timedWait(call, waitNanos);
                }
            }
            List<Content> result = future.get();
            if (call.budget.expired() || call.abandoned.get() || call.inlineStrictExpired()) {
                if (call.inlineStrictExpired()) TraceStore.put("vector.budget.exceeded", true);
                call.abandoned.set(true);
                traceVectorBudget("deadline_exhausted", call, future.cancel(false));
                return List.of();
            }
            traceVectorBudget("completed", call, false);
            return result;
        } catch (TimeoutException timeout) {
            if (call.inlineStrictExpired()) TraceStore.put("vector.budget.exceeded", true);
            call.abandoned.set(true);
            traceVectorBudget("deadline_exhausted", call, future.cancel(false));
            return List.of();
        } catch (InterruptedException interrupted) {
            call.abandoned.set(true);
            traceVectorBudget("caller_interrupted", call, future.cancel(false));
            Thread.currentThread().interrupt();
            return List.of();
        } catch (ExecutionException failure) {
            if (failure.getCause() instanceof Error error) throw error;
            traceVectorBudget("execution_failed", call, false);
            return List.of();
        }
    }

    private static Long vectorBudgetMillis(Object value) {
        if (value == null) return null;
        if (!(value instanceof Number) && !(value instanceof String)) return -1L;
        try {
            BigDecimal number = new BigDecimal(String.valueOf(value).trim());
            if (number.signum() < 0) return -1L;
            return number.min(BigDecimal.valueOf(120_000L)).longValueExact();
        } catch (NumberFormatException | ArithmeticException invalid) {
            return -1L;
        }
    }

    private static void traceVectorBudget(String reason, VectorCall call, boolean cancelAccepted) {
        boolean finished = call != null && call.finished.get();
        TraceStore.put("vector.budget.reason", reason);
        TraceStore.put("vector.budget.cancelAccepted", cancelAccepted);
        TraceStore.put("vector.budget.workerStartedAtReturn", finished || call != null && call.started.get());
        TraceStore.put("vector.budget.workerFinishedAtReturn", finished);
        if (!"completed".equals(reason)) {
            traceVectorRetrievalResult(0, 0, reason, "budget");
            if (call == null || !call.started.get()) {
                new VectorRetrievalObservation().finish(0, 0, "budget", "request_budget_low");
            }
        }
    }

    private static final class VectorCall {
        final TimeBudget budget;
        final AtomicBoolean abandoned = new AtomicBoolean();
        final AtomicBoolean started = new AtomicBoolean();
        final AtomicBoolean finished = new AtomicBoolean();
        volatile long inlineStrictDeadlineNanos = Long.MAX_VALUE;
        VectorCall(TimeBudget budget) { this.budget = budget; }
        boolean inlineStrictExpired() {
            long deadline = inlineStrictDeadlineNanos;
            return deadline != Long.MAX_VALUE && deadline - System.nanoTime() <= 0L;
        }
        void check() throws TimeoutException {
            if (abandoned.get() || budget.expired() || inlineStrictExpired()) throw new TimeoutException("vector_budget_exhausted");
        }
    }

    private ContentRetriever vectorRetriever(VectorCall call) {
        // indexName은 사용하는 VectorStore 구현체에 따라 다를 수 있으나,
        // 여기서는 기본 Store를 래핑하여 반환합니다.
        //
        // [HARDENING]
        // - vecTopK(또는 vectorTopK) 힌트가 Query.metadata()로 내려오는 경우, 고정 5개가 아니라
        // 요청별로 maxResults를 동적으로 적용한다.
        // - sid(Session) 가 있으면 (세션 SHORT_TERM) OR (GLOBAL_KNOWLEDGE)로 제한 검색하여
        // 불필요한 오염/스팸 컨텍스트를 줄인다.
        return new ContentRetriever() {
            @Override
            public List<Content> retrieve(Query q) {
                VectorRetrievalObservation observation = new VectorRetrievalObservation();
                if (q == null || q.text() == null || q.text().isBlank()) {
                    traceVectorRetrievalStart(0, 0, 0.0d);
                    traceVectorRetrievalResult(observation, 0, 0, "blank_query", "none");
                    return List.of();
                }
                if (embeddingModel instanceof NoopEmbeddingModel) {
                    traceVectorRetrievalStart(0, 0, 0.0d);
                    traceVectorRetrievalResult(observation, 0, 0, "noop_embedding_model", "provider_disabled");
                    return List.of();
                }

                Map<String, Object> meta = toMetaMap(q);
                int k = resolveTopK(meta, 5);
                double minScore = resolveMinScore(meta, DEFAULT_VECTOR_MIN_SCORE);
                String sid = Objects.toString(meta.get(META_SID), "").trim();
                int diversityPoolK = (maxChunksPerDoc > 0) ? Math.min(30, Math.max(k, k * 3)) : k;
                int poolK = (vectorPoisonGuard != null)
                        ? Math.min(30, Math.max(diversityPoolK, k * 4))
                        : diversityPoolK;
                traceVectorRetrievalStart(k, poolK, minScore);

                long retrievalBegan = System.nanoTime();
                try {
                    if (nightmareBreaker != null && nightmareBreaker.isOpen(NightmareKeys.RETRIEVAL_VECTOR_POISON)) {
                        TraceStore.put("vector.poisoning.bypass", true);
                        traceVectorRetrievalResult(observation, 0, 0, "breaker_open", "breaker_open");
                        return List.of();
                    }

                    String qText = q.text();
                    if (vectorPoisonGuard != null) {
                        qText = vectorPoisonGuard.sanitizeQueryForVectorSearch(qText);
                    }

                    if (call != null) call.check();
                    long embeddingBegan = System.nanoTime();
                    Embedding emb = embedRetrievalQuery(qText);
                    TraceStore.put("rag.pipeline.embedding.latencyMs", (System.nanoTime() - embeddingBegan) / 1_000_000);
                    TraceStore.put("rag.pipeline.embedding.dimensions", emb == null ? 0 : emb.vector().length);
                    org.slf4j.LoggerFactory.getLogger("rag.pipeline").debug(
                            "[rag-pipeline] stage=embedding elapsedMs={} dimensions={} cacheHits={} cacheMisses={}",
                            TraceStore.get("rag.pipeline.embedding.latencyMs"), TraceStore.get("rag.pipeline.embedding.dimensions"),
                            TraceStore.get("embeddingCache.hit.count"), TraceStore.get("embeddingCache.miss.count"));
                    if (call != null) call.check();
                    if (emb == null || emb.vector() == null || emb.vector().length == 0) {
                        traceVectorRetrievalResult(observation, 0, 0, "empty_embedding", "embedding_empty");
                        return List.of();
                    }


                    // [PATCH] doc_type + (optional) scope 필터를 적용하되,
                    // 너무 선택적이면(few/zero matches) 단계적으로 완화(fail-soft)
                    Filter scopeFilter = (scopeFilterEnabled ? buildScopeFilterFromMeta(meta) : null);
                    boolean usedScope = (scopeFilter != null);

                    Filter filter = buildSidOnlyFilterForSid(sid);
                    if (docTypeFilterEnabled) {
                        filter = andSafe(filter, buildDocTypeAllowedFilter());
                        filter = andSafe(filter, buildDocTypeAllowedFilterFromMeta(meta));
                    }
                    if (usedScope) {
                        filter = andSafe(filter, scopeFilter);
                    }

                    EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                            .queryEmbedding(emb)
                            .maxResults(poolK)
                            .minScore(minScore)
                            .filter(filter)
                            .build();

                    // Relax candidates in priority order (scope -> docType). Built eagerly so
                    // the parallel fan-out can overlap the wire calls; the serial path keeps
                    // issuing them under the same conditions as before.
                    EmbeddingSearchRequest relaxedScopeReq = null;
                    if (usedScope) {
                        Filter relaxedScope = buildSidOnlyFilterForSid(sid);
                        if (docTypeFilterEnabled) {
                            relaxedScope = andSafe(relaxedScope, buildDocTypeAllowedFilter());
                            relaxedScope = andSafe(relaxedScope, buildDocTypeAllowedFilterFromMeta(meta));
                        }
                        relaxedScopeReq = EmbeddingSearchRequest.builder()
                                .queryEmbedding(emb)
                                .maxResults(poolK)
                                .minScore(minScore)
                                .filter(relaxedScope)
                                .build();
                    }
                    EmbeddingSearchRequest relaxedDocReq = docTypeFilterEnabled
                            ? EmbeddingSearchRequest.builder()
                                    .queryEmbedding(emb)
                                    .maxResults(poolK)
                                    .minScore(minScore)
                                    .filter(buildSidOnlyFilterForSid(sid))
                                    .build()
                            : null;

                    if (call != null) call.check();
                    long vectorBegan = System.nanoTime();
                    List<EmbeddingMatch<TextSegment>> matches = vectorParallelEnabled
                            ? searchVectorCandidates(request, relaxedScopeReq, relaxedDocReq, call, observation)
                            : searchVectorCandidatesSerial(request, relaxedScopeReq, relaxedDocReq, call, observation);
                    TraceStore.put("rag.pipeline.vector.latencyMs", (System.nanoTime() - vectorBegan) / 1_000_000);
                    if (call != null) call.check();

                    int rawMatchCount = matches == null ? 0 : matches.size();
                    matches = evaluateVectorPoison(matches, sid, "rag.vector.content-retriever");

                    if (vectorQualityGuard != null && matches != null) {
                        matches = vectorQualityGuard.filterMatches(matches, qText, "rag.vector");
                    }

                    if (call != null) call.check();
                    if (matches == null || matches.isEmpty()) {
                        traceVectorRetrievalResult(observation, 
                                rawMatchCount,
                                0,
                                rawMatchCount == 0 ? "no_matches" : "filtered_empty",
                                "none");
                        return List.of();
                    }
                    List<Content> out = selectDiverseVectorContents(matches, k, q);
                    if (call != null) call.check();
                    traceVectorRetrievalResult(observation, rawMatchCount, out.size(), out.isEmpty() ? "content_empty" : "none", "none");
                    return out;
                } catch (TimeoutException expired) {
                    traceVectorRetrievalResult(observation, 0, 0, "deadline_exhausted", "budget");
                    return List.of();
                } catch (Exception e) {
                    String failureClass = e.getClass().getSimpleName();
                    traceVectorRetrievalResult(observation, 0, 0, "exception", failureClass);
                    log.debug("[LangChainRAGService] fail-soft stage={}", "contentRetriever.retrieve");
                    log.debug("[RAG] retrieve failed (fail-soft) failureClass={}", failureClass);
                    return List.of();
                } finally {
                    long elapsed = (System.nanoTime() - retrievalBegan) / 1_000_000;
                    TraceStore.put("rag.pipeline.retrieval.latencyMs", elapsed);
                    org.slf4j.LoggerFactory.getLogger("rag.pipeline").debug(
                            "[rag-pipeline] stage=retrieval elapsedMs={} returnedCount={}", elapsed,
                            TraceStore.get("vector.retrieval.keptCount"));
                }
            }
        };
    }

    /**
     * Retrieve verified knowledge snippets (DomainKnowledge) stored in the global
     * KB vector space,
     * filtered by {@code kb_domain}.
     *
     * <p>
     * This is used to give certain KB domains (e.g. UAW thumbnails) a "priority
     * recall" pass before
     * the broader semantic retrieval. Filtering by kb_domain is done client-side to
     * stay compatible
     * with embedding stores that may not support arbitrary metadata AND filters.
     */
    public List<Content> retrieveGlobalKbDomain(Query query, String kbDomain, int topK, double minScore,
            int poolK) {
        if (query == null || query.text() == null || query.text().isBlank()) {
            return List.of();
        }
        if (kbDomain == null || kbDomain.isBlank()) {
            return List.of();
        }
        if (topK <= 0) {
            return List.of();
        }
        if (embeddingModel == null || embeddingModel instanceof NoopEmbeddingModel) {
            return List.of();
        }

        int maxResults = Math.max(topK, Math.max(1, poolK));
        // Keep the pool bounded to avoid big remote fetches in worst-case.
        maxResults = Math.min(maxResults, 64);

        double domainMinScore = (minScore > 0 && minScore <= 1.0) ? minScore : DEFAULT_VECTOR_MIN_SCORE;
        double requestMinScore = Math.max(domainMinScore, resolveMinScore(toMetaMap(query), domainMinScore));

        try {
            Embedding queryEmbedding = embedRetrievalQuery(query.text());
            EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                    .queryEmbedding(queryEmbedding)
                    .maxResults(maxResults)
                    .minScore(requestMinScore)
                    // Global KB space only
                    .filter(metadataKey(META_SID).isEqualTo(activeGlobalSid()))
                    .build();

            EmbeddingSearchResult<TextSegment> result = embeddingStore.search(request);
            if (result == null || result.matches() == null || result.matches().isEmpty()) {
                return List.of();
            }

            List<Content> out = new ArrayList<>();
            for (EmbeddingMatch<TextSegment> match : result.matches()) {
                if (match == null || match.embedded() == null) {
                    continue;
                }
                TextSegment seg = match.embedded();
                String dom = null;
                try {
                    dom = seg.metadata() != null ? seg.metadata().getString("kb_domain") : null;
                } catch (Exception ignore) {
                    log.debug("[LangChainRAGService] fail-soft stage={}", "globalKbDomain.metadata");
                    dom = null;
                }
                if (dom == null || !kbDomain.equalsIgnoreCase(dom)) {
                    continue;
                }

                // Preserve TextSegment metadata (kb_domain/kb_entity/source/url/title, ...)
                out.add(Content.from(seg));
                if (out.size() >= topK) {
                    break;
                }
            }
            return out;
        } catch (Exception e) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "retrieveGlobalKbDomain");
            log.debug("[RAG] retrieveGlobalKbDomain failed (fail-soft). errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            return List.of();
        }
    }

    private static List<EmbeddingMatch<TextSegment>> matchesOf(EmbeddingSearchResult<TextSegment> result) {
        return (result == null || result.matches() == null) ? Collections.emptyList() : result.matches();
    }

    private static List<EmbeddingMatch<TextSegment>> matchesOfOutcome(VectorQueryOutcome outcome) {
        return (outcome == null) ? Collections.emptyList() : matchesOf(outcome.result());
    }

    /** Legacy serial relax chain ??identical issue order/conditions to the pre-parallel code. */
    private List<EmbeddingMatch<TextSegment>> searchVectorCandidatesSerial(
            EmbeddingSearchRequest request, EmbeddingSearchRequest relaxedScopeReq, EmbeddingSearchRequest relaxedDocReq,
            VectorCall call, VectorRetrievalObservation observation) throws TimeoutException {
        List<EmbeddingMatch<TextSegment>> matches = matchesOf(searchCandidateObserved(request, observation).result());
        if (call != null) call.check();
        if (relaxedScopeReq != null && matches.size() < Math.max(1, scopeFilterMinMatches)) {
            traceVectorFilterRelaxed("vector.scopeFilter.relaxed");
            EmbeddingSearchResult<TextSegment> relaxedScopeRes = null;
            try {
                relaxedScopeRes = searchCandidateObserved(relaxedScopeReq, observation).result();
            } catch (RuntimeException storeFailure) {
                if (Thread.currentThread().isInterrupted()) throw storeFailure;
                log.debug("[RAG] optional vector scope relaxation failed failureClass={}",
                        storeFailure.getClass().getSimpleName());
            }
            if (call != null) call.check();
            if (relaxedScopeRes != null && relaxedScopeRes.matches() != null
                    && !relaxedScopeRes.matches().isEmpty()) {
                matches = relaxedScopeRes.matches();
            }
        }
        if (relaxedDocReq != null && matches.size() < Math.max(1, docTypeFilterMinMatches)) {
            traceVectorFilterRelaxed("vector.docTypeFilter.relaxed");
            EmbeddingSearchResult<TextSegment> relaxedResult = null;
            try {
                relaxedResult = searchCandidateObserved(relaxedDocReq, observation).result();
            } catch (RuntimeException storeFailure) {
                if (Thread.currentThread().isInterrupted()) throw storeFailure;
                log.debug("[RAG] optional vector docType relaxation failed failureClass={}",
                        storeFailure.getClass().getSimpleName());
            }
            if (call != null) call.check();
            if (relaxedResult != null && relaxedResult.matches() != null
                    && !relaxedResult.matches().isEmpty()) {
                matches = relaxedResult.matches();
            }
        }
        return matches;
    }

    /**
     * Staged budget-inheriting relaxation over the candidate chain.
     * Stage 0 (strict) always executes first; scope and docType relaxation stages execute
     * only when earlier stages remain below their min-matches bar and share one deadline.
     * Running inline on the owned budget worker when {@code call != null} eliminates
     * {@code FederatedEmbeddingStore} per-store {@code Semaphore(1)} self-collision and
     * nested {@code vectorBudgetExecutor} slot exhaustion.
     */
    private List<EmbeddingMatch<TextSegment>> searchVectorCandidates(
            EmbeddingSearchRequest request, EmbeddingSearchRequest relaxedScopeReq, EmbeddingSearchRequest relaxedDocReq,
            VectorCall call, VectorRetrievalObservation observation) throws TimeoutException {
        int plannedCandidates = 1 + (relaxedScopeReq != null ? 1 : 0) + (relaxedDocReq != null ? 1 : 0);
        if (plannedCandidates == 1) {
            return matchesOf(searchCandidateDedup(request, call, observation));
        }

        long budgetMs = Math.max(100L, vectorBudgetMs);
        if (call != null) {
            budgetMs = Math.min(budgetMs, Math.max(0L, call.budget.remainingMillis()));
        }
        long deadlineNanos = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(budgetMs);

        int completedCount = 0;
        int evaluatedCount = 0;
        int skippedDedup = 0;
        boolean exceeded = false;
        boolean unconfirmedFailure = false;

        StageResult stage0 = executeBudgetedStage(request, deadlineNanos, call, observation);
        evaluatedCount++;
        if (stage0.dedupSkipped()) skippedDedup++;
        else if (stage0.completed()) completedCount++;
        if (stage0.timedOut()) exceeded = true;
        if (stage0.unconfirmed()) unconfirmedFailure = true;

        List<EmbeddingMatch<TextSegment>> matches = matchesOfOutcome(stage0.outcome());

        if (relaxedScopeReq != null && matches.size() < Math.max(1, scopeFilterMinMatches)) {
            traceVectorFilterRelaxed("vector.scopeFilter.relaxed");
            if (call != null) call.check();
            StageResult stage1 = executeBudgetedStage(relaxedScopeReq, deadlineNanos, call, observation);
            evaluatedCount++;
            if (stage1.dedupSkipped()) skippedDedup++;
            else if (stage1.completed()) completedCount++;
            if (stage1.timedOut()) exceeded = true;
            if (stage1.unconfirmed()) unconfirmedFailure = true;
            List<EmbeddingMatch<TextSegment>> stage1Matches = matchesOfOutcome(stage1.outcome());
            if (!stage1.timedOut() && !stage1Matches.isEmpty()) {
                matches = stage1Matches;
            }
        }

        if (relaxedDocReq != null && matches.size() < Math.max(1, docTypeFilterMinMatches)) {
            traceVectorFilterRelaxed("vector.docTypeFilter.relaxed");
            if (call != null) call.check();
            StageResult stage2 = executeBudgetedStage(relaxedDocReq, deadlineNanos, call, observation);
            evaluatedCount++;
            if (stage2.dedupSkipped()) skippedDedup++;
            else if (stage2.completed()) completedCount++;
            if (stage2.timedOut()) exceeded = true;
            if (stage2.unconfirmed()) unconfirmedFailure = true;
            List<EmbeddingMatch<TextSegment>> stage2Matches = matchesOfOutcome(stage2.outcome());
            if (!stage2.timedOut() && !stage2Matches.isEmpty()) {
                matches = stage2Matches;
            }
        }

        if (exceeded) {
            TraceStore.put("vector.budget.exceeded", true);
            observation.unconfirmed = true;
        } else if (unconfirmedFailure) {
            observation.unconfirmed = true;
        }
        TraceStore.put("vector.parallel.candidateCount", plannedCandidates);
        TraceStore.put("vector.parallel.completedCount", completedCount);
        TraceStore.put("vector.relax.shortCircuitedCount", Math.max(0, plannedCandidates - evaluatedCount));
        if (skippedDedup > 0) {
            TraceStore.put("vector.retrieval.zeroDedup.skipped", skippedDedup);
        }
        return matches;
    }

    private record StageResult(
            VectorQueryOutcome outcome,
            boolean completed,
            boolean dedupSkipped,
            boolean timedOut,
            boolean unconfirmed) {
    }

    private StageResult executeBudgetedStage(
            EmbeddingSearchRequest req,
            long deadlineNanos,
            VectorCall call,
            VectorRetrievalObservation observation) throws TimeoutException {
        String signature = vectorQuerySignature(req);
        if (vectorZeroDedupHit(signature)) {
            return new StageResult(
                    new VectorQueryOutcome(new EmbeddingSearchResult<>(Collections.emptyList()), true, true),
                    false, true, false, false);
        }
        long remainingNanos = deadlineNanos - System.nanoTime();
        if (remainingNanos <= 0L) {
            return new StageResult(new VectorQueryOutcome(null, false, false), false, false, true, true);
        }

        if (call != null) {
            long prevDeadline;
            synchronized (call) {
                prevDeadline = call.inlineStrictDeadlineNanos;
                call.inlineStrictDeadlineNanos = Math.min(prevDeadline, deadlineNanos);
                call.notifyAll();
            }
            call.check();
            VectorQueryOutcome out = null;
            try {
                out = searchCandidateObserved(req, observation);
            } catch (Exception storeFailure) {
                log.debug("[RAG] staged vector search failed failureClass={}", storeFailure.getClass().getSimpleName());
                out = new VectorQueryOutcome(null, false, false);
            } finally {
                synchronized (call) {
                    if (call.inlineStrictExpired()) {
                        call.abandoned.set(true);
                    } else {
                        call.inlineStrictDeadlineNanos = prevDeadline;
                    }
                    call.notifyAll();
                }
            }
            boolean timedOut = System.nanoTime() > deadlineNanos || call.inlineStrictExpired();
            boolean validResult = out != null && out.result() != null && out.result().matches() != null;
            if (!timedOut && out != null && !out.dedupSkipped() && out.zeroCacheable()
                    && out.result() != null && (out.result().matches() == null || out.result().matches().isEmpty())) {
                vectorZeroDedupRecord(signature, call);
            }
            boolean unconfirmed = timedOut || !validResult || !out.zeroCacheable();
            return new StageResult(out, validResult && !timedOut, false, timedOut, unconfirmed);
        }

        Future<VectorQueryOutcome> future = null;
        boolean rejected = false;
        try {
            future = vectorBudgetExecutor.submit(ContextPropagation.wrapCallable(() -> {
                try {
                    return searchCandidateObserved(req, observation);
                } catch (Exception storeFailure) {
                    return new VectorQueryOutcome(null, false, false);
                }
            }));
        } catch (RejectedExecutionException ex) {
            rejected = true;
        }

        VectorQueryOutcome out = null;
        boolean timedOut = false;
        if (rejected) {
            TraceStore.put("vector.budget.poolRejected", true);
            return new StageResult(new VectorQueryOutcome(null, false, false), false, false, false, true);
        } else if (future != null) {
            try {
                out = future.get(remainingNanos, TimeUnit.NANOSECONDS);
            } catch (TimeoutException timeout) {
                future.cancel(false);
                timedOut = true;
                out = new VectorQueryOutcome(null, false, false);
            } catch (InterruptedException ie) {
                future.cancel(false);
                Thread.currentThread().interrupt();
                timedOut = true;
                out = new VectorQueryOutcome(null, false, false);
            } catch (ExecutionException failed) {
                out = new VectorQueryOutcome(null, false, false);
            }
        }

        boolean validResult = out != null && out.result() != null && out.result().matches() != null;
        if (!timedOut && out != null && !out.dedupSkipped() && out.zeroCacheable()
                && out.result() != null && (out.result().matches() == null || out.result().matches().isEmpty())) {
            vectorZeroDedupRecord(signature, null);
        }
        boolean unconfirmed = timedOut || !validResult || !out.zeroCacheable();
        return new StageResult(out, validResult && !timedOut, false, timedOut, unconfirmed);
    }

    private List<Content> selectDiverseVectorContents(
            List<EmbeddingMatch<TextSegment>> matches, int k, Query q) {
        if (matches == null || matches.isEmpty() || k <= 0) {
            return List.of();
        }
        var graphScope = QueryUtils.generalGraphScope(q).orElse(null);
        int perDocCap = Math.max(0, maxChunksPerDoc);
        Set<String> seenTexts = new HashSet<>();
        Map<String, Integer> perDocCounts = new HashMap<>();
        List<Content> selected = new ArrayList<>(k);
        List<Content> overflow = new ArrayList<>();
        int exactDupDropped = 0;

        for (EmbeddingMatch<TextSegment> match : matches) {
            if (match == null || match.embedded() == null) {
                continue;
            }
            TextSegment seg = match.embedded();
            String text = seg.text();
            if (text == null || text.isBlank()) {
                continue;
            }
            String normText = text.strip();
            if (!seenTexts.add(normText)) {
                exactDupDropped++;
                continue;
            }
            TextSegment projected = projectSourceUrlLocator(seg);
            var gated = com.example.lms.service.rag.graph.GeneralGraphVectorGate.content(
                    generalGraphVectorGate, graphScope, projected);
            if (gated.isEmpty()) {
                continue;
            }
            Content content = gated.get();
            String docKey = docGroupKey(projected.metadata());
            if (perDocCap > 0 && docKey != null && perDocCounts.getOrDefault(docKey, 0) >= perDocCap) {
                overflow.add(content);
                continue;
            }
            selected.add(content);
            if (docKey != null) {
                perDocCounts.merge(docKey, 1, Integer::sum);
            }
            if (selected.size() >= k) {
                break;
            }
        }

        if (selected.size() < k && !overflow.isEmpty()) {
            for (Content extra : overflow) {
                if (selected.size() >= k) {
                    break;
                }
                selected.add(extra);
                String docKey = extra.textSegment() == null ? null : docGroupKey(extra.textSegment().metadata());
                if (docKey != null) {
                    perDocCounts.merge(docKey, 1, Integer::sum);
                }
            }
        }

        TraceStore.put("vector.retrieval.dedupDroppedCount", exactDupDropped);
        TraceStore.put("vector.retrieval.distinctDocCount", perDocCounts.size());
        return selected;
    }

    private static final Set<String> GENERIC_LOCATOR_LABELS = Set.of(
            "kb", "memory", "legacy", "vector", "local_doc", "graph", "web");

    private static TextSegment projectSourceUrlLocator(TextSegment seg) {
        if (seg == null || seg.metadata() == null) {
            return seg;
        }
        Map<String, Object> md = seg.metadata().toMap();
        if (md == null || md.isEmpty()) {
            return seg;
        }
        Object rawSource = md.get("source");
        String sourceVal = rawSource == null ? "" : String.valueOf(rawSource).trim();
        if ("attachment".equalsIgnoreCase(sourceVal)) {
            return seg;
        }
        for (String existingKey : new String[] { "url", "link" }) {
            Object val = md.get(existingKey);
            if (val != null && !String.valueOf(val).trim().isEmpty()) {
                return seg;
            }
        }
        if (!sourceVal.isEmpty() && isValidHttpUrl(sourceVal)) {
            return seg;
        }
        String projectedCandidate = null;
        for (String altKey : new String[] { "document_url", "uri", "source_url", "origin_url" }) {
            Object raw = md.get(altKey);
            if (raw != null) {
                String candidate = String.valueOf(raw).trim();
                if (isValidHttpUrl(candidate)) {
                    projectedCandidate = candidate;
                    break;
                }
            }
        }
        if (projectedCandidate == null) {
            return seg;
        }
        if (!sourceVal.isEmpty() && !GENERIC_LOCATOR_LABELS.contains(sourceVal.toLowerCase(Locale.ROOT))) {
            // Preserve custom non-generic non-URL source labels only if no document_url/source_url was needed?
            // Actually RagEvidenceAttributionService inspects 'url' BEFORE 'source', so projecting 'url' is safe
            // whenever 'url'/'link' were absent and 'source' is not a valid HTTP URL (while keeping 'attachment' fenced above).
        }
        Metadata copied = seg.metadata().copy();
        copied.put("url", projectedCandidate);
        return TextSegment.from(seg.text(), copied);
    }

    private static boolean isValidHttpUrl(String value) {
        if (value == null || value.length() > 2048) {
            return false;
        }
        return value.regionMatches(true, 0, "http://", 0, 7)
                || value.regionMatches(true, 0, "https://", 0, 8);
    }

    private static String docGroupKey(Metadata metadata) {
        if (metadata == null) {
            return null;
        }
        Map<String, Object> md = metadata.toMap();
        if (md == null || md.isEmpty()) {
            return null;
        }
        for (String key : new String[] {
                VectorMetaKeys.META_PARENT_DOC_ID,
                VectorMetaKeys.META_DOC_ID,
                "url",
                "source_url",
                VectorMetaKeys.META_SOURCE_PATH,
                "file_path"
        }) {
            Object raw = md.get(key);
            if (raw != null) {
                String s = String.valueOf(raw).trim();
                if (!s.isEmpty()) {
                    return key + ":" + s;
                }
            }
        }
        Object srcRaw = md.get("source");
        if (srcRaw != null) {
            String src = String.valueOf(srcRaw).trim();
            String lower = src.toLowerCase(Locale.ROOT);
            if (!src.isEmpty() && !Set.of("kb", "memory", "legacy", "web", "attachment", "local_doc", "graph")
                    .contains(lower)) {
                return "source:" + src;
            }
        }
        return null;
    }

    private VectorQueryOutcome searchCandidateObserved(EmbeddingSearchRequest req, VectorRetrievalObservation observation) {
        String key = "vector.federated.zeroCacheObservations";
        VectorZeroObservations fresh = new VectorZeroObservations();
        Object existing = TraceStore.putIfAbsent(key, fresh);
        if (existing != null && !(existing instanceof VectorZeroObservations)) {
            observation.unconfirmed = true;
            return new VectorQueryOutcome(observedVectorSearch(req, observation), false, false);
        }
        VectorZeroObservations observations = existing instanceof VectorZeroObservations value ? value : fresh;
        TraceStore.putInternal(key, observations);
        if (TraceStore.get(key) != observations) {
            observation.unconfirmed = true;
            return new VectorQueryOutcome(observedVectorSearch(req, observation), false, false);
        }
        java.util.concurrent.atomic.AtomicBoolean cacheableZero = observations.open(req);
        try {
            EmbeddingSearchResult<TextSegment> result = observedVectorSearch(req, observation);
            if (!cacheableZero.get() || TraceStore.get(key) != observations) observation.unconfirmed = true;
            return new VectorQueryOutcome(result, false,
                    TraceStore.get(key) == observations && cacheableZero.get() && result != null && result.matches() != null);
        } finally {
            observations.close(req, cacheableZero);
        }
    }

    // Keep the empty registry until request-context cleanup; removal could race another candidate.
    private static final class VectorZeroObservations
            implements com.example.lms.vector.FederatedEmbeddingStore.SearchObservations {
        private final Map<EmbeddingSearchRequest, java.util.concurrent.atomic.AtomicBoolean> active = new java.util.IdentityHashMap<>();
        private final Map<EmbeddingSearchRequest, java.util.concurrent.atomic.AtomicBoolean> aliases = new java.util.IdentityHashMap<>();
        synchronized java.util.concurrent.atomic.AtomicBoolean open(EmbeddingSearchRequest req) {
            java.util.concurrent.atomic.AtomicBoolean value = new java.util.concurrent.atomic.AtomicBoolean(true);
            active.put(req, value);
            return value;
        }
        @Override public synchronized java.util.concurrent.atomic.AtomicBoolean apply(EmbeddingSearchRequest req) {
            java.util.concurrent.atomic.AtomicBoolean value = active.get(req);
            return value != null ? value : aliases.get(req);
        }
        @Override public synchronized Runnable link(java.util.concurrent.atomic.AtomicBoolean parent, EmbeddingSearchRequest child) {
            if (parent == null || !(active.containsValue(parent) || aliases.containsValue(parent))) return () -> {};
            // A branch records its own result; only failure propagates to its parent.
            java.util.concurrent.atomic.AtomicBoolean value = new java.util.concurrent.atomic.AtomicBoolean(true);
            aliases.put(child, value);
            return () -> closeAlias(child, value, parent);
        }
        private synchronized void closeAlias(EmbeddingSearchRequest child, java.util.concurrent.atomic.AtomicBoolean value,
                                             java.util.concurrent.atomic.AtomicBoolean parent) {
            if (aliases.get(child) == value) {
                if (!value.get()) parent.set(false);
                aliases.remove(child);
            }
        }
        synchronized void close(EmbeddingSearchRequest req, java.util.concurrent.atomic.AtomicBoolean value) {
            if (active.get(req) == value) active.remove(req);
        }
        @Override public String toString() { return "vector-zero-observations"; }
    }

    /** Single-candidate path: run inline, still honoring the zero-result dedup. */
    private EmbeddingSearchResult<TextSegment> searchCandidateDedup(EmbeddingSearchRequest req, VectorCall call, VectorRetrievalObservation observation) throws TimeoutException {
        String signature = vectorQuerySignature(req);
        if (vectorZeroDedupHit(signature)) {
            TraceStore.put("vector.retrieval.zeroDedup.skipped", 1);
            return new EmbeddingSearchResult<>(Collections.emptyList());
        }
        VectorQueryOutcome outcome = searchCandidateObserved(req, observation);
        EmbeddingSearchResult<TextSegment> result = outcome.result();
        if (outcome.zeroCacheable() && (result == null || result.matches() == null || result.matches().isEmpty())) {
            vectorZeroDedupRecord(signature, call);
        }
        return result;
    }

    private boolean vectorZeroDedupHit(String signature) {
        if (signature == null || vectorZeroDedupMs <= 0L) return false;
        Long at = vectorZeroDedup.get(signature);
        if (at == null) return false;
        if (System.nanoTime() - at.longValue() > TimeUnit.MILLISECONDS.toNanos(vectorZeroDedupMs)) {
            vectorZeroDedup.remove(signature, at);
            return false;
        }
        return true;
    }

    private void vectorZeroDedupRecord(String signature, VectorCall call) throws TimeoutException {
        if (signature == null || vectorZeroDedupMs <= 0L) return;
        if (call != null) call.check();
        vectorZeroDedup.put(signature, System.nanoTime());
        if (vectorZeroDedup.size() > 512) {
            long cutoff = System.nanoTime() - TimeUnit.MILLISECONDS.toNanos(vectorZeroDedupMs);
            vectorZeroDedup.values().removeIf(at -> at.longValue() < cutoff);
        }
    }

    /** Zero results are reusable only for the same query, including its embedding space. */
    private static String vectorQuerySignature(EmbeddingSearchRequest req) {
        if (req == null) return null;
        StringBuilder sig = new StringBuilder(96);
        sig.append("k=").append(req.maxResults()).append(";s=").append(req.minScore());
        Embedding e = req.queryEmbedding();
        sig.append(";v=").append(e == null ? "0" : com.example.lms.util.HashUtil.sha256(java.util.Arrays.toString(e.vector())));
        var producer = com.example.lms.vector.FingerprintedEmbedding.producerOf(e);
        if (producer != null) sig.append(";p=").append(producer.fingerprint());
        sig.append(";f=");
        filterSignature(req.filter(), sig);
        return sig.toString();
    }

    private static void filterSignature(Filter f, StringBuilder out) {
        if (f == null) { out.append("null"); return; }
        if (f instanceof IsEqualTo x) { out.append("eq(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsNotEqualTo x) { out.append("ne(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsGreaterThan x) { out.append("gt(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsGreaterThanOrEqualTo x) { out.append("gte(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsLessThan x) { out.append("lt(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsLessThanOrEqualTo x) { out.append("lte(").append(x.key()).append(',').append(x.comparisonValue()).append(')'); return; }
        if (f instanceof IsIn x) { out.append("in(").append(x.key()).append(',').append(x.comparisonValues()).append(')'); return; }
        if (f instanceof IsNotIn x) { out.append("nin(").append(x.key()).append(',').append(x.comparisonValues()).append(')'); return; }
        if (f instanceof Not x) { out.append("not("); filterSignature(x.expression(), out); out.append(')'); return; }
        if (f instanceof And x) { out.append("and("); filterSignature(x.left(), out); out.append(','); filterSignature(x.right(), out); out.append(')'); return; }
        if (f instanceof Or x) { out.append("or("); filterSignature(x.left(), out); out.append(','); filterSignature(x.right(), out); out.append(')'); return; }
        out.append(f.getClass().getSimpleName()).append('#').append(System.identityHashCode(f));
    }

    private static final class VectorQueryOutcome {
        private final EmbeddingSearchResult<TextSegment> result;
        private final boolean dedupSkipped;
        private final boolean zeroCacheable;
        VectorQueryOutcome(EmbeddingSearchResult<TextSegment> result, boolean dedupSkipped) {
            this(result, dedupSkipped, true);
        }
        VectorQueryOutcome(EmbeddingSearchResult<TextSegment> result, boolean dedupSkipped, boolean zeroCacheable) {
            this.result = result;
            this.dedupSkipped = dedupSkipped;
            this.zeroCacheable = zeroCacheable;
        }
        EmbeddingSearchResult<TextSegment> result() { return result; }
        boolean dedupSkipped() { return dedupSkipped; }
        boolean zeroCacheable() { return zeroCacheable; }
    }

    // ---- Query metadata helpers (version-safe) ----
    @SuppressWarnings("unchecked")
    private static Map<String, Object> toMetaMap(Query q) {
        return QueryUtils.metadata(q);
    }

    private static int resolveTopK(Map<String, Object> meta, int def) {
        int k = metaInt(meta, "vectorTopK", -1);
        String sourceKey = k > 0 ? "vectorTopK" : null;
        if (k <= 0) {
            k = metaInt(meta, "vecTopK", -1);
            sourceKey = k > 0 ? "vecTopK" : sourceKey;
        }
        if (k <= 0) {
            k = metaInt(meta, "vec_top_k", -1);
            sourceKey = k > 0 ? "vec_top_k" : sourceKey;
        }
        if (k <= 0) {
            k = def;
        }
        int bounded = Math.max(1, Math.min(k, 50));
        if (bounded != k) {
            TraceStore.put("vector.retrieval.topK.clamped", true);
            TraceStore.put("vector.retrieval.topK.clampReason", k > 50 ? "max_exceeded" : "min_exceeded");
            if (sourceKey != null) {
                TraceStore.put("vector.retrieval.topK.key",
                        SafeRedactor.traceLabelOrFallback(sourceKey, "unknown"));
            }
        }
        return bounded;
    }

    private static double resolveMinScore(Map<String, Object> meta, double def) {
        Object v = meta != null ? meta.get("vecMinScore") : null;
        if (v == null)
            v = meta != null ? meta.get("vectorMinScore") : null;
        if (v instanceof Number n) {
            double d = n.doubleValue();
            if (d > 0 && d <= 1.0) {
                return d;
            }
            log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                    "resolveMinScore.parse", "invalid_number");
            TraceStore.put("vector.retrieval.minScore.parseFallback", true);
            TraceStore.put("vector.retrieval.minScore.errorType", "invalid_number");
            return def;
        }
        if (v instanceof String s) {
            try {
                double d = Double.parseDouble(s.trim());
                if (d > 0 && d <= 1.0) {
                    return d;
                }
                log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                        "resolveMinScore.parse", "invalid_number");
                TraceStore.put("vector.retrieval.minScore.parseFallback", true);
                TraceStore.put("vector.retrieval.minScore.errorType", "invalid_number");
                return def;
            } catch (NumberFormatException ignore) {
                log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                        "resolveMinScore.parse", "invalid_number");
                TraceStore.put("vector.retrieval.minScore.parseFallback", true);
                TraceStore.put("vector.retrieval.minScore.errorType", "invalid_number");
                return def;
            }
        }
        return def;
    }

    private static int metaInt(Map<String, Object> meta, String key, int def) {
        if (meta == null || key == null)
            return def;
        Object v = meta.get(key);
        if (v instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                        "metaInt.parse", "invalid_number");
                TraceStore.put("vector.retrieval.metaInt.parseFallback", true);
                TraceStore.put("vector.retrieval.metaInt.errorType", "invalid_number");
                TraceStore.put("vector.retrieval.metaInt.key",
                        SafeRedactor.traceLabelOrFallback(key, "unknown"));
                return def;
            }
            return n.intValue();
        }
        if (v instanceof String s) {
            try {
                return Integer.parseInt(s.trim());
            } catch (NumberFormatException ignore) {
                log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                        "metaInt.parse", "invalid_number");
                TraceStore.put("vector.retrieval.metaInt.parseFallback", true);
                TraceStore.put("vector.retrieval.metaInt.errorType", "invalid_number");
                TraceStore.put("vector.retrieval.metaInt.key",
                        SafeRedactor.traceLabelOrFallback(key, "unknown"));
                return def;
            }
        }
        return def;
    }

    private Filter buildFilterForSid(String sid, boolean includeDocType) {
        Filter sidFilter = buildSidOnlyFilterForSid(sid);
        if (!includeDocType || !docTypeFilterEnabled) {
            return sidFilter;
        }
        Filter dt = buildDocTypeAllowedFilter();
        if (dt == null) {
            return sidFilter;
        }
        try {
            // sid AND doc_type
            return sidFilter.and(dt);
        } catch (Throwable t) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "buildFilterForSid.and");
            // AND 연산 미지원/예외 시 sid-only로 폴백 (client-side guard가 보완)
            return sidFilter;
        }
    }

    private Filter buildSidOnlyFilterForSid(String sid) {
        try {
            String s = (sid == null) ? "" : sid.trim();

            // __TRANSIENT__ is treated as "no session" (global only)
            if ("__TRANSIENT__".equalsIgnoreCase(s)) {
                s = "";
            }

            // 글로벌 풀(EmbeddingStoreManager 기본값)
            Filter global = metadataKey(META_SID).isEqualTo(activeGlobalSid());

            if (!s.isBlank()) {
                // Compatibility: some components store numeric sids, others store "chat-<n>".
                Filter session = metadataKey(META_SID).isEqualTo(s);
                if (s.matches("\\d+")) {
                    session = session.or(metadataKey(META_SID).isEqualTo("chat-" + s));
                } else if (s.startsWith("chat-") && s.length() > 5 && s.substring(5).matches("\\d+")) {
                    session = session.or(metadataKey(META_SID).isEqualTo(s.substring(5)));
                }
                return session.or(global);
            }
            return global;
        } catch (Exception ex) {
            // fail-closed: on filter build errors, only allow global pool.
            log.debug("[LangChainRAGService] fail-soft stage={}", "buildSidOnlyFilterForSid");
            log.warn("[AWX][rag][vector] metadata filter failed failureReason={} errorType={} sidHash={}", "metadata-filter-error", SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown"), SafeRedactor.hashValue(sid));
            return metadataKey(META_SID).isEqualTo(activeGlobalSid());
        }
    }

    private Filter buildDocTypeAllowedFilter() {
        if (docTypeAllowedCsv == null || docTypeAllowedCsv.isBlank()) return null;
        Filter out = null;
        for (String t : docTypeAllowedCsv.split(",")) {
            String type = (t == null) ? "" : t.trim().toUpperCase(java.util.Locale.ROOT);
            if (type.isBlank()) continue;
            Filter one = metadataKey(VectorMetaKeys.META_DOC_TYPE).isEqualTo(type);
            out = (out == null) ? one : out.or(one);
        }
        return out;
    }


    /**
     * Build a doc_type allowlist filter from query metadata (allowed_doc_types).
     *
     * <p>Fail-soft and safe by default:
     * <ul>
     *   <li>Filters out internal/noisy types (LOG/TRACE/QUARANTINE)</li>
     *   <li>Intersects with server-side allowed list (vector.retrieval.docTypeFilter.allowed) when present</li>
     * </ul>
     * </p>
     */
    private Filter buildDocTypeAllowedFilterFromMeta(Map<String, Object> meta) {
        if (meta == null || meta.isEmpty()) return null;
        Object v = meta.get(VectorMetaKeys.META_ALLOWED_DOC_TYPES);
        if (v == null) return null;

        String csv = String.valueOf(v).trim();
        if (csv.isBlank()) return null;

        java.util.Set<String> requested = new java.util.LinkedHashSet<>();
        for (String t : csv.split(",")) {
            String s = (t == null) ? "" : t.trim().toUpperCase(java.util.Locale.ROOT);
            if (!s.isBlank()) requested.add(s);
        }
        // Always exclude internal/noisy types
        requested.remove("LOG");
        requested.remove("TRACE");
        requested.remove("QUARANTINE");

        if (requested.isEmpty()) return null;

        // Intersect with server-side allowlist when configured
        java.util.Set<String> safe = new java.util.LinkedHashSet<>();
        if (docTypeAllowedCsv != null && !docTypeAllowedCsv.isBlank()) {
            for (String t : docTypeAllowedCsv.split(",")) {
                String s = (t == null) ? "" : t.trim().toUpperCase(java.util.Locale.ROOT);
                if (!s.isBlank()) safe.add(s);
            }
            safe.remove("LOG");
            safe.remove("TRACE");
            safe.remove("QUARANTINE");
        }
        if (!safe.isEmpty()) {
            requested.retainAll(safe);
        }
        if (requested.isEmpty()) return null;

        Filter out = null;
        for (String dt : requested) {
            Filter one = metadataKey(VectorMetaKeys.META_DOC_TYPE).isEqualTo(dt);
            out = (out == null) ? one : out.or(one);
        }
        return out;
    }

    /**
     * Build a scope filter from query metadata (scope_anchor_key / scope_part_key).
     * Only applied when {@code vector.retrieval.scopeFilter.enabled=true}.
     */
    private Filter buildScopeFilterFromMeta(Map<String, Object> meta) {
        if (!scopeFilterEnabled) return null;
        if (meta == null || meta.isEmpty()) return null;

        String anchor = String.valueOf(meta.getOrDefault(VectorMetaKeys.META_SCOPE_ANCHOR_KEY, "")).trim();
        if (anchor.isBlank()) return null;

        // Normalize to match ingest-side normalization
        anchor = ScopeHeuristics.normalizeKey(anchor);
        if (anchor.isBlank()) return null;

        Filter f = metadataKey(VectorMetaKeys.META_SCOPE_ANCHOR_KEY).isEqualTo(anchor);

        String kind = String.valueOf(meta.getOrDefault(VectorMetaKeys.META_SCOPE_KIND, "")).trim();
        String part = String.valueOf(meta.getOrDefault(VectorMetaKeys.META_SCOPE_PART_KEY, "")).trim();
        if ("PART".equalsIgnoreCase(kind) && !part.isBlank()) {
            String pk = ScopeHeuristics.normalizeKey(part);
            if (!pk.isBlank()) {
                f = andSafe(f, metadataKey(VectorMetaKeys.META_SCOPE_PART_KEY).isEqualTo(pk));
            }
        }
        return f;
    }

    private Filter andSafe(Filter left, Filter right) {
        if (left == null) return right;
        if (right == null) return left;
        try {
            return left.and(right);
        } catch (Throwable t) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "andSafe");
            return left;
        }
    }


    public List<String> retrieveRagContext(String query, String sid) {
        try {
            // 벡터 기능 OFF 상태 빠른 탈출
            if (embeddingModel instanceof NoopEmbeddingModel) {
                log.info("[RAG] EmbeddingModel is NoopEmbeddingModel; skipping vector search");
                return java.util.Collections.emptyList();
            }

            if (nightmareBreaker != null && nightmareBreaker.isOpen(NightmareKeys.RETRIEVAL_VECTOR_POISON)) {
                TraceStore.put("vector.poisoning.bypass", true);
                return java.util.Collections.emptyList();
            }

            String qText = (query == null) ? "" : query;
            if (vectorPoisonGuard != null) {
                qText = vectorPoisonGuard.sanitizeQueryForVectorSearch(qText);
            }

            // 1. 질문 임베딩
            Embedding emb = embedRetrievalQuery(qText);
            if (emb == null || emb.vector() == null || emb.vector().length == 0) {
                log.warn("[RAG] empty embedding returned; skipping vector search");
                return java.util.Collections.emptyList();
            }

            // 2. 검색 요청 객체 생성 (LangChain4j 1.0.x 스타일)
            // - 세션이 있으면: (sid == 요청 sid) OR (sid == __PRIVATE__)
            // - 세션이 없으면: (sid == __PRIVATE__)
            int poolK = Math.min(30, Math.max(5, 5 * 4));

            // [PATCH] doc_type 필터를 적용하되, 너무 선택적이면(few/zero matches) sid-only로 완화(fail-soft)
            Filter filter = buildFilterForSid(sid, true);

            EmbeddingSearchRequest request = EmbeddingSearchRequest.builder()
                    .queryEmbedding(emb)
                    .maxResults(poolK)
                    .minScore(DEFAULT_VECTOR_MIN_SCORE)
                    .filter(filter)
                    .build();

            // 3. 검색 수행
            EmbeddingSearchResult<TextSegment> result = embeddingStore.search(request);
            List<EmbeddingMatch<TextSegment>> matches = (result == null || result.matches() == null)
                    ? Collections.emptyList()
                    : result.matches();

            if (docTypeFilterEnabled && matches.size() < Math.max(1, docTypeFilterMinMatches)) {
                try {
                    TraceStore.put("vector.docTypeFilter.relaxed", true);
                } catch (Exception ex) {
                    log.debug("[AWX][rag][trace] vector trace skipped stage=doc_type_filter_relaxed errorType={}",
                            ex.getClass().getSimpleName());
                }
                Filter relaxed = buildFilterForSid(sid, false);
                EmbeddingSearchRequest relaxedRequest = EmbeddingSearchRequest.builder()
                        .queryEmbedding(emb)
                        .maxResults(poolK)
                        .minScore(DEFAULT_VECTOR_MIN_SCORE)
                        .filter(relaxed)
                        .build();
                EmbeddingSearchResult<TextSegment> relaxedResult = embeddingStore.search(relaxedRequest);
                if (relaxedResult != null && relaxedResult.matches() != null) {
                    matches = relaxedResult.matches();
                }
            }

            matches = evaluateVectorPoison(matches, sid, "rag.vector.context-retriever");
            if (vectorQualityGuard != null && matches != null) {
                matches = vectorQualityGuard.filterMatches(matches, qText, "rag.vector");
            }

            if (matches == null || matches.isEmpty()) {
                log.debug("[RAG] Vector 0 matches sidHash={}", SafeRedactor.hashValue(sid));
                return java.util.Collections.emptyList();
            }

            List<String> out = new ArrayList<>();
            Set<String> seenTexts = new HashSet<>();
            for (EmbeddingMatch<TextSegment> match : matches) {
                if (match == null || match.embedded() == null)
                    continue;
                String text = match.embedded().text();
                if (text == null || text.isBlank() || !seenTexts.add(text.strip()))
                    continue;
                out.add(text);
                if (out.size() >= 5) {
                    break;
                }
            }
            return out;

        } catch (Exception e) {
            log.debug("[LangChainRAGService] fail-soft stage={}", "retrieveRagContext");
            log.warn("[AWX][rag][vector] retrieve failed failureReason={} errorType={}", "retrieve-error", SafeRedactor.traceLabelOrFallback(e.getClass().getSimpleName(), "unknown"));
            return Collections.emptyList();
        }
    }

    private List<EmbeddingMatch<TextSegment>> evaluateVectorPoison(
            List<EmbeddingMatch<TextSegment>> matches,
            String sid,
            String stage) {
        if (vectorPoisonGuard == null) {
            return matches == null ? Collections.emptyList() : matches;
        }

        NightmareBreaker.CallPermit permit = null;
        long startedNs = System.nanoTime();
        try {
            if (nightmareBreaker != null) {
                permit = nightmareBreaker.acquire(NightmareKeys.RETRIEVAL_VECTOR_POISON, stage);
            }
        } catch (NightmareBreaker.OpenCircuitException open) {
            TraceStore.put("vector.poisoning.bypass", true);
            TraceStore.put("vector.poisoning.bypassReason", "breaker_open");
            return Collections.emptyList();
        } catch (Throwable admissionFailure) {
            TraceStore.put("vector.poisoning.evaluationFailure", true);
            TraceStore.put("vector.poisoning.failureClass",
                    SafeRedactor.traceLabelOrFallback(
                            admissionFailure.getClass().getSimpleName(), "unknown"));
            return Collections.emptyList();
        }

        int raw = matches == null ? 0 : matches.size();
        try {
            List<EmbeddingMatch<TextSegment>> filtered = raw == 0
                    ? Collections.emptyList()
                    : vectorPoisonGuard.filterMatches(matches, sid);
            if (filtered == null) {
                filtered = Collections.emptyList();
            }
            int dropped = Math.max(0, raw - filtered.size());
            double ratio = raw == 0 ? 0.0d : (double) dropped / (double) raw;
            boolean poison = raw >= 3 && dropped >= 2 && ratio >= 0.60d;

            if (permit != null) {
                if (raw < 3) {
                    permit.completeAbandoned(stage, "sample_insufficient");
                } else if (poison) {
                    permit.completeRejected(stage, "poison_ratio_exceeded");
                } else {
                    permit.completeSuccess(Math.max(0L,
                            (System.nanoTime() - startedNs) / 1_000_000L));
                }
            }

            if (poison && sidRotationAdvisor != null) {
                try {
                    sidRotationAdvisor.recordPoison(
                            sid,
                            "retrieval_vector_poison ratio="
                                    + String.format(java.util.Locale.ROOT, "%.2f", ratio));
                } catch (Exception advisorFailure) {
                    String advisorStage = "rag.vector.context-retriever".equals(stage)
                            ? "retrieveRagContext.sidRotationAdvisor"
                            : "sidRotationAdvisor.recordPoison";
                    log.debug("[LangChainRAGService] fail-soft stage={} errorType={}",
                            advisorStage,
                            advisorFailure.getClass().getSimpleName());
                }
            }
            return filtered;
        } catch (Throwable evaluationFailure) {
            if (permit != null) {
                permit.completeFailure(
                        NightmareBreaker.classify(evaluationFailure),
                        evaluationFailure,
                        stage);
            }
            TraceStore.put("vector.poisoning.evaluationFailure", true);
            TraceStore.put("vector.poisoning.failureClass",
                    SafeRedactor.traceLabelOrFallback(
                            evaluationFailure.getClass().getSimpleName(), "unknown"));
            return Collections.emptyList();
        }
    }

    private static String messageOf(Throwable t) {
        return t == null ? "" : String.valueOf(t);
    }

    private static int messageLength(Throwable t) {
        return messageOf(t).length();
    }
}
