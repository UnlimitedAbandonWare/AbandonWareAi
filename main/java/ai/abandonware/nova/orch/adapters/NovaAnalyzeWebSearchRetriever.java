package ai.abandonware.nova.orch.adapters;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.infra.exec.ContextPropagation;
import com.example.lms.search.policy.SearchPolicyDecision;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.AnalyzeSearchTimeoutTrace;
import com.example.lms.service.rag.AnalyzeWebSearchRetriever;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HtmlTextUtil;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.rag.query.Query;
import org.apache.lucene.analysis.Analyzer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import reactor.netty.http.client.PrematureCloseException;

import java.io.EOFException;
import java.io.IOException;
import java.nio.channels.ClosedChannelException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.Callable;
import java.util.concurrent.CancellationException;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;

/**
 * Nova overlay implementation of {@link AnalyzeWebSearchRetriever}.
 *
 * <p>Fixes:</p>
 * <ul>
 *   <li>Only attempts Brave JSON flattening when the snippet actually looks like Brave JSON.</li>
 *   <li>Better URL extraction for de-duplication when snippets are HTML or stage-tagged.</li>
 * </ul>
 */
public class NovaAnalyzeWebSearchRetriever extends AnalyzeWebSearchRetriever implements ContentRetriever {

    private static final Logger log = LoggerFactory.getLogger(NovaAnalyzeWebSearchRetriever.class);
    private static final int DEFAULT_SEARCH_ADMISSION_LIMIT = 64;
    private static final long ADMISSION_RECHECK_NS = TimeUnit.MILLISECONDS.toNanos(10);

    private static final Pattern HREF_DQ = Pattern.compile("href=\\\"(https?://[^\\\"\\s>]+)\\\"", Pattern.CASE_INSENSITIVE);
    private static final Pattern HREF_SQ = Pattern.compile("href='(https?://[^'\\s>]+)'", Pattern.CASE_INSENSITIVE);
    private static final Pattern BARE_URL = Pattern.compile("(https?://\\S+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern SOURCE_LINE = Pattern.compile("(?im)^\\h*(?:url|source):\\h*(\\S[^\\r\\n]*)");
    private static final Pattern TITLE_LINE = Pattern.compile("(?im)^\\h*title:\\h*([^\\r\\n]+)");

    private final Analyzer analyzer; // signature compatibility
    private final WebSearchProvider webSearchProvider;
    private final QueryContextPreprocessor preprocessor;
    private final RoutingPlanService routingPlanService;
    private final SearchPolicyEngine searchPolicyEngine;
    private final ExecutorService searchIoExecutor;
    private final ObjectMapper objectMapper;
    private final Object searchAdmissionConfigLock = new Object();
    private final AtomicInteger activeSearchLeases = new AtomicInteger();
    private final AtomicInteger waitingSearchAdmissions = new AtomicInteger();
    private volatile Semaphore searchAdmissionPermits =
            new Semaphore(DEFAULT_SEARCH_ADMISSION_LIMIT, true);

    private volatile int timeoutMs = 4500;
    private volatile int webTopK = 10;

    public NovaAnalyzeWebSearchRetriever(
            Analyzer analyzer,
            WebSearchProvider webSearchProvider,
            @Qualifier("guardrailQueryPreprocessor") QueryContextPreprocessor preprocessor,
            RoutingPlanService routingPlanService,
            SearchPolicyEngine searchPolicyEngine,
            @Qualifier("searchIoExecutor") ExecutorService searchIoExecutor,
            ObjectMapper objectMapper) {
        super(analyzer, webSearchProvider, preprocessor, routingPlanService, searchPolicyEngine, searchIoExecutor);
        this.analyzer = analyzer;
        this.webSearchProvider = Objects.requireNonNull(webSearchProvider);
        this.preprocessor = Objects.requireNonNull(preprocessor);
        this.routingPlanService = Objects.requireNonNull(routingPlanService);
        this.searchPolicyEngine = Objects.requireNonNull(searchPolicyEngine);
        this.searchIoExecutor = Objects.requireNonNull(searchIoExecutor);
        this.objectMapper = (objectMapper != null) ? objectMapper : new ObjectMapper();
    }

    @Override
    public void setTimeoutMs(int ms) {
        super.setTimeoutMs(ms);
        this.timeoutMs = ms;
    }

    @org.springframework.beans.factory.annotation.Value("${search.analyze.timeout-ms:4500}")
    void configureTimeoutMs(int ms) {
        setTimeoutMs(ms);
    }

    @Override
    public void setWebTopK(int k) {
        super.setWebTopK(k);
        this.webTopK = k;
    }

    @org.springframework.beans.factory.annotation.Value("${search.executor.io.max-size:64}")
    void configureSearchAdmissionLimit(int requestedLimit) {
        resetSearchAdmissionLimit(requestedLimit);
    }

    void setSearchAdmissionLimitForTest(int requestedLimit) {
        resetSearchAdmissionLimit(requestedLimit);
    }

    private static boolean matchesPreparedQuery(String query, Object identity) {
        return !query.isBlank() && identity instanceof String hash
                && hash.equals(com.example.lms.util.HashUtil.sha256(query));
    }

    @Override
    public List<Content> retrieve(Query query) {
        if (requestCancelled()) {
            return Collections.emptyList();
        }
        String originalQuery = (query != null && query.text() != null) ? query.text().trim() : "";
        Map<String, Object> qMeta = com.example.lms.service.rag.QueryUtils.metadata(query);
        Object preparedQueryHash = qMeta.get("web.chatWorkflowPreparedQueryHash");
        boolean chatWorkflowQueryPrepared = matchesPreparedQuery(originalQuery, preparedQueryHash)
                || (qMeta.get("web.chatWorkflowPreparedQueryHashes") instanceof List<?> hashes
                    && !originalQuery.isBlank() && hashes.contains(com.example.lms.util.HashUtil.sha256(originalQuery)));
        if (!chatWorkflowQueryPrepared) {
            Map<String, Object> meta = new LinkedHashMap<>();
            meta.put("purpose", "WEB_SEARCH");
            originalQuery = preprocessor.enrich(originalQuery, meta);
        }
        if (originalQuery == null || originalQuery.isBlank()) {
            return Collections.emptyList();
        }

        final long operationTimeoutMs = effectiveOperationTimeoutMs();
        if (operationTimeoutMs <= 0L) {
            traceDeadlineExceeded(originalQuery, "before_policy", operationTimeoutMs);
            return Collections.emptyList();
        }
        final long deadlineNs = deadlineAfterMillis(operationTimeoutMs);

        SearchPolicyDecision spDecision = null;
        try {
            spDecision = searchPolicyEngine.decide(originalQuery, qMeta);
        } catch (Exception e) {
            traceSearchPolicyFailure(originalQuery, "decide", e);
            log.debug("[Analyze][nova] search policy failed failureReason={} errorType={} queryHash={} queryLength={}",
                    analyzeFailureReason(e),
                    analyzeErrorType(e),
                    SafeRedactor.hashValue(originalQuery),
                    originalQuery.length());
        }

        boolean explicitWebTopK = qMeta.containsKey("webTopK");
        int calculatedTopK = metaInt(qMeta, "webTopK", this.webTopK);
        if (!explicitWebTopK && spDecision != null) {
            calculatedTopK = safeTuneTopK(calculatedTopK, spDecision, originalQuery);
        }
        int minCit = metaInt(qMeta, "minCitations", 0);
        Integer guardMinCit = GuardContextHolder.getOrDefault().getMinCitations();
        if (guardMinCit != null) {
            minCit = Math.max(minCit, guardMinCit);
        }
        final int reqTopK = Math.max(calculatedTopK, Math.max(1, minCit));

        List<String> basePlan = List.of(originalQuery);
        boolean routingPlanFailed = false;
        boolean routingPlanTimedOut = false;
        if (chatWorkflowQueryPrepared) {
            TraceStore.put("chat.search.queryPlanReused", true);
        } else {
            int plannerMax = 8;
            if (spDecision != null) {
                plannerMax = safeTunePlannerMax(plannerMax, spDecision, originalQuery);
            }

            CompletionService<List<String>> planCompletions =
                    new ExecutorCompletionService<>(searchIoExecutor);
            final int boundedPlannerMax = plannerMax;
            final String plannedOriginalQuery = originalQuery;
            long phaseStartedNs = System.nanoTime();
            long planBudgetMs = Math.min(1500L, remainingMillis(deadlineNs) / 2);
            long planDeadlineNs = Math.min(deadlineNs, deadlineAfterMillis(planBudgetMs));
            SubmittedWork<List<String>> planWork = submitLeased(
                    planCompletions,
                    ContextPropagation.wrapCallable(
                            () -> routingPlanService.plan(plannedOriginalQuery, null, boundedPlannerMax)),
                    "routing_plan",
                    planDeadlineNs,
                    planBudgetMs,
                    originalQuery);
            try {
                Future<List<String>> completedPlan = planWork == null ? null
                        : pollUntilDeadline(planCompletions, planDeadlineNs);
                if (completedPlan == null) {
                    if (planWork != null) {
                        cancelAndTrace(List.of(planWork), "routing_plan", phaseStartedNs,
                                planBudgetMs, true, originalQuery);
                        traceDeadlineExceeded(originalQuery, "routing_plan", planBudgetMs);
                    } else if (Thread.currentThread().isInterrupted() || remainingMillis(planDeadlineNs) > 0L) {
                        return Collections.emptyList();
                    }
                    routingPlanFailed = true;
                    routingPlanTimedOut = true;
                } else {
                    try {
                        List<String> planned = completedPlan.get();
                        basePlan = planned == null ? Collections.emptyList() : planned;
                    } catch (ExecutionException | CancellationException planFailure) {
                        routingPlanFailed = true;
                        routingPlanTimedOut = "timeout".equals(analyzeFailureReason(planFailure));
                        traceRoutingPlanFailure(originalQuery, planFailure);
                    }
                }
            } catch (InterruptedException interrupted) {
                cancelAndTrace(List.of(planWork), "routing_plan", phaseStartedNs,
                        planBudgetMs, false, originalQuery);
                traceInterruptedPoll(originalQuery, interrupted);
                Thread.currentThread().interrupt();
                return Collections.emptyList();
            }
        }

        List<String> queries = Collections.emptyList();
        if (routingPlanTimedOut) {
            if (Thread.currentThread().isInterrupted() || remainingMillis(deadlineNs) <= 0L) {
                return Collections.emptyList();
            }
            TraceStore.put("nova.analyze.routingPlanFallback", "original_query");
            queries = List.of(originalQuery);
        } else if (!routingPlanFailed) {
            queries = spDecision != null && !chatWorkflowQueryPrepared
                    ? safeApplyPolicy(basePlan, originalQuery, spDecision) : basePlan;
            if (queries == null || queries.isEmpty()) {
                queries = List.of(originalQuery);
            }
        }

        final String retrievalOriginalQuery = originalQuery;
        final AtomicBoolean preparedOriginalLegFailed = new AtomicBoolean();
        final AtomicBoolean originalRetryRejected = new AtomicBoolean();
        boolean observedPreparedOriginalTerminalEmpty = false;
        List<String> merged = new ArrayList<>();
        if (!queries.isEmpty()) {
            long phaseStartedNs = System.nanoTime();
            CompletionService<PlannedEvidence> completions =
                    new ExecutorCompletionService<>(searchIoExecutor);
            List<SubmittedWork<PlannedEvidence>> submitted = new ArrayList<>();
            var submittedFutures = new HashSet<Future<PlannedEvidence>>();
            List<String> pending = queries.stream().filter(q -> q != null && !q.isBlank()).toList();
            int nextQuery = 0;
            int completedCount = 0;
            boolean lateCompletion = false;
            while (!requestCancelled() && (nextQuery < pending.size() || completedCount < submitted.size())) {
                try {
                    Future<PlannedEvidence> completed = completions.poll();
                    if (completed == null) {
                        long leftNs = deadlineNs - System.nanoTime();
                        if (leftNs <= 0L) {
                            break;
                        }
                        boolean hasOutstanding = completedCount < submitted.size();
                        boolean needsAdmission = nextQuery < pending.size();
                        if (needsAdmission) {
                            SearchLease lease = tryAcquireSearchLease(deadlineNs, !hasOutstanding);
                            if (lease != null) {
                                String q = pending.get(nextQuery);
                                SubmittedWork<PlannedEvidence> work = submitWithLease(completions,
                                        ContextPropagation.wrapCallable(() -> {
                                            try {
                                                 if (!retrievalOriginalQuery.equals(q)) {
                                                     return new PlannedEvidence(webSearchProvider.search(q, reqTopK),
                                                             System.nanoTime(), null);
                                                 }
                                                 var observed = TraceStore.withSearchOutcome(
                                                         () -> webSearchProvider.search(q, reqTopK));
                                                 return new PlannedEvidence(observed.result(), System.nanoTime(), observed.outcome());
                                            } catch (Exception e) {
                                                if (retrievalOriginalQuery.equals(q)) {
                                                    if (chatWorkflowQueryPrepared) {
                                                        preparedOriginalLegFailed.set(true);
                                                    }
                                                    String reason = analyzeFailureReason(e);
                                                    if ("auth_failure".equals(reason) || "rate_limited".equals(reason)
                                                            || "cancelled".equals(reason)) {
                                                        originalRetryRejected.set(true);
                                                    }
                                                }
                                                tracePlannedSearchFailure(q, e);
                                                 return new PlannedEvidence(Collections.emptyList(), System.nanoTime(), null);
                                            }
                                        }), "planned_search", deadlineNs, originalQuery, lease);
                                if (work != null) {
                                    submitted.add(work);
                                    submittedFutures.add(work.future());
                                } else if (remainingMillis(deadlineNs) <= 0L) {
                                    continue;
                                }
                                nextQuery++;
                                continue;
                            }
                        }
                        if (!hasOutstanding) {
                            break;
                        }
                        // Take a completion as soon as it arrives. While more queries are pending,
                        // also recheck capacity that other requests may have released.
                        long waitNs = deadlineNs - System.nanoTime();
                        if (needsAdmission) {
                            waitNs = Math.min(waitNs, ADMISSION_RECHECK_NS);
                        }
                        completed = completions.poll(Math.max(0L, waitNs), TimeUnit.NANOSECONDS);
                        if (completed == null) {
                            continue;
                        }
                    }
                    if (!submittedFutures.remove(completed)) {
                        continue;
                    }
                    completedCount++;
                    if (completed.isCancelled()) {
                        traceSubsystemFailure();
                        continue;
                    }
                    try {
                        PlannedEvidence evidence = completed.get();
                        if (evidence.completedAtNs() - deadlineNs > 0L) {
                            lateCompletion = true;
                            continue;
                        }
                        List<String> part = evidence.snippets();
                        if (part == null || part.isEmpty()) {
                            String reason = hybridFailureReason(evidence.originalHybridOutcome());
                            if (reason != null) {
                                originalRetryRejected.set(true);
                                TraceStore.put("web.analyze.plannedSearch.failureReason", reason);
                            }
                        }
                        if (chatWorkflowQueryPrepared
                                && (part == null || part.isEmpty())
                                && !preparedOriginalLegFailed.get()) {
                            observedPreparedOriginalTerminalEmpty = true;
                        }
                        if (part != null && !part.isEmpty()) {
                            merged.addAll(part);
                        }
                    } catch (Exception e) {
                        if (rootCause(e) instanceof java.util.concurrent.TimeoutException
                                && deadlineNs - System.nanoTime() <= 0L) {
                            lateCompletion = true;
                        }
                        log.debug("[Analyze][nova] partial search failure failureReason={} errorType={} queryHash={} queryLength={}",
                                analyzeFailureReason(e),
                                analyzeErrorType(e),
                                SafeRedactor.hashValue(originalQuery),
                                originalQuery.length());
                        tracePartialSearchFailure(originalQuery, e);
                    }
                } catch (InterruptedException interrupted) {
                    traceInterruptedPoll(originalQuery, interrupted);
                    Thread.currentThread().interrupt();
                    break;
                }
            }

            boolean timedOut = !requestCancelled() && remainingMillis(deadlineNs) <= 0L
                    && (lateCompletion || completedCount < submitted.size());
            if (!requestCancelled() && nextQuery < pending.size() && remainingMillis(deadlineNs) <= 0L) {
                traceDeadlineExceeded(originalQuery, "planned_search", operationTimeoutMs);
            }
            cancelAndTrace(submitted, "planner_search", phaseStartedNs,
                    operationTimeoutMs, timedOut, originalQuery);
            if (submitted.isEmpty() || requestCancelled()) {
                return Collections.emptyList();
            }
        }

        List<String> flattened = new ArrayList<>();
        for (String raw : merged) {
            Optional<List<String>> maybeJson = tryFlattenBraveJson(raw, reqTopK);
            if (maybeJson.isPresent()) {
                flattened.addAll(maybeJson.get());
            } else {
                flattened.add(raw);
            }
        }

        LinkedHashMap<String, String> dedup = new LinkedHashMap<>();
        for (String snippet : flattened) {
            if (snippet == null || snippet.isBlank()) {
                continue;
            }
            String url = extractUrl(snippet);
            String key = (url != null && !url.isBlank()) ? url : snippet;
            dedup.putIfAbsent(key, snippet);
        }

        boolean suppressDuplicatePreparedFallback =
                chatWorkflowQueryPrepared && observedPreparedOriginalTerminalEmpty;
        if (suppressDuplicatePreparedFallback) {
            TraceStore.put("nova.analyze.preparedLegEmptyRetrySuppressed", true);
        }
        if (originalRetryRejected.get()) {
            TraceStore.put("nova.analyze.originalLegRetrySuppressed", true);
        }
        if (dedup.isEmpty() && !routingPlanTimedOut && !suppressDuplicatePreparedFallback
                && !originalRetryRejected.get() && !requestCancelled()) {
            List<String> fallback = searchOriginalWithinDeadline(
                    originalQuery,
                    reqTopK,
                    deadlineNs,
                    operationTimeoutMs);
            for (String raw : fallback) {
                Optional<List<String>> maybeJson = tryFlattenBraveJson(raw, reqTopK);
                List<String> items = maybeJson.orElse(List.of(raw));
                for (String s : items) {
                    if (s == null || s.isBlank()) {
                        continue;
                    }
                    String url = extractUrl(s);
                    String key = (url != null && !url.isBlank()) ? url : s;
                    dedup.putIfAbsent(key, s);
                }
            }
        }

        return requestCancelled() ? Collections.emptyList() : dedup.values().stream()
                .limit(reqTopK)
                .map(this::toAttributedContent)
                .collect(Collectors.toList());
    }

    private Content toAttributedContent(String snippet) {
        String rawUrl = extractUrl(snippet);
        if (rawUrl == null) {
            rawUrl = RagEvidenceAttributionService.firstUrlFromText(snippet);
        }
        String sourceUrl = RagEvidenceAttributionService.sanitizePublicUrl(rawUrl);
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("retrieval_lane", "nova_analyze");
        if (sourceUrl != null) {
            meta.put("url", sourceUrl);
            meta.put("source", sourceUrl);
        }
        Matcher titleLine = TITLE_LINE.matcher(snippet);
        String title = titleLine.find() ? HtmlTextUtil.stripAndCollapse(titleLine.group(1))
                : HtmlTextUtil.extractSearchSourceTitle(snippet);
        title = SafeRedactor.safeMessage(title, 180);
        if (title != null && !title.isBlank()) {
            meta.put("title", title);
        }
        return Content.from(TextSegment.from(snippet, Metadata.from(meta)));
    }

    private long effectiveOperationTimeoutMs() {
        long configuredMs = Math.max(250L, timeoutMs);
        TimeBudget requestBudget = TimeBudgetContext.get();
        if (requestBudget == null) {
            return configuredMs;
        }
        return Math.max(0L, Math.min(configuredMs, requestBudget.remainingMillis()));
    }

    private static long deadlineAfterMillis(long timeoutMillis) {
        long now = System.nanoTime();
        long timeoutNs = TimeUnit.MILLISECONDS.toNanos(Math.max(0L, timeoutMillis));
        return timeoutNs >= Long.MAX_VALUE - now ? Long.MAX_VALUE : now + timeoutNs;
    }

    private static long remainingMillis(long deadlineNs) {
        long remainingNs = deadlineNs - System.nanoTime();
        if (remainingNs <= 0L) {
            return 0L;
        }
        return Math.max(1L, TimeUnit.NANOSECONDS.toMillis(remainingNs));
    }

    private static boolean requestCancelled() {
        var run = ChatRunExecutionContext.current();
        return Thread.currentThread().isInterrupted() || (run != null && run.isCancellationRequested());
    }

    private record PlannedEvidence(List<String> snippets, long completedAtNs, String originalHybridOutcome) {}

    private static String hybridFailureReason(String outcome) {
        if (outcome == null) return null;
        return switch (outcome) {
            case "AUTH_OR_CONFIG" -> "auth_failure";
            case "RATE_LIMIT" -> "rate_limited";
            case "TIMEOUT_OR_BUDGET" -> "timeout";
            case "CLIENT_CANCELLED" -> "cancelled";
            case "EXECUTOR_SATURATED" -> "executor_saturated";
            default -> null;
        };
    }

    private static <T> Future<T> pollUntilDeadline(
            CompletionService<T> completions,
            long deadlineNs) throws InterruptedException {
        long remainingNs = deadlineNs - System.nanoTime();
        return remainingNs <= 0L ? null : completions.poll(remainingNs, TimeUnit.NANOSECONDS);
    }

    private <T> SubmittedWork<T> submitLeased(
            CompletionService<T> completions,
            Callable<T> task,
            String stage,
            long deadlineNs,
            long operationTimeoutMs,
            String query) {
        if (requestCancelled()) {
            return null;
        }
        if (remainingMillis(deadlineNs) <= 0L) {
            traceDeadlineExceeded(query, stage, operationTimeoutMs);
            return null;
        }
        SearchLease lease;
        try {
            lease = tryAcquireSearchLease(deadlineNs, true);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            traceInterruptedPoll(query, interrupted);
            return null;
        }
        if (lease == null) {
            if (remainingMillis(deadlineNs) <= 0L) {
                traceDeadlineExceeded(query, stage, operationTimeoutMs);
            } else {
                traceAdmissionFailure(query, stage, null);
            }
            return null;
        }
        return submitWithLease(completions, task, stage, deadlineNs, query, lease);
    }

    private <T> SubmittedWork<T> submitWithLease(CompletionService<T> completions, Callable<T> task,
            String stage, long deadlineNs, String query, SearchLease lease) {
        if (requestCancelled() || remainingMillis(deadlineNs) <= 0L) {
            lease.close();
            return null;
        }
        LeasedTask<T> leasedTask = new LeasedTask<>(task, lease, Thread.currentThread(), deadlineNs);
        try {
            Future<T> future = completions.submit(leasedTask);
            if (leasedTask.inlineExecutionRejected()) {
                traceAdmissionFailure(query, stage, null);
                return null;
            }
            return new SubmittedWork<>(future, leasedTask);
        } catch (RejectedExecutionException rejected) {
            leasedTask.cancelBeforeStart();
            traceAdmissionFailure(query, stage, rejected);
            return null;
        }
    }

    private List<String> searchOriginalWithinDeadline(
            String originalQuery,
            int reqTopK,
            long deadlineNs,
            long operationTimeoutMs) {
        long phaseStartedNs = System.nanoTime();
        if (remainingMillis(deadlineNs) <= 0L) {
            traceDeadlineExceeded(originalQuery, "original_fallback", operationTimeoutMs);
            return Collections.emptyList();
        }
        CompletionService<List<String>> completions =
                new ExecutorCompletionService<>(searchIoExecutor);
        SubmittedWork<List<String>> work = submitLeased(
                completions,
                ContextPropagation.wrapCallable(() -> webSearchProvider.search(originalQuery, reqTopK)),
                "original_fallback",
                deadlineNs,
                operationTimeoutMs,
                originalQuery);
        if (work == null) {
            return Collections.emptyList();
        }
        try {
            Future<List<String>> completed = pollUntilDeadline(completions, deadlineNs);
            if (completed == null) {
                cancelAndTrace(List.of(work), "original_fallback", phaseStartedNs,
                        operationTimeoutMs, true, originalQuery);
                traceDeadlineExceeded(originalQuery, "original_fallback", operationTimeoutMs);
                return Collections.emptyList();
            }
            List<String> result = completed.get();
            return result == null ? Collections.emptyList() : result;
        } catch (InterruptedException interrupted) {
            cancelAndTrace(List.of(work), "original_fallback", phaseStartedNs,
                    operationTimeoutMs, false, originalQuery);
            traceInterruptedPoll(originalQuery, interrupted);
            Thread.currentThread().interrupt();
            return Collections.emptyList();
        } catch (ExecutionException | CancellationException failure) {
            log.debug("[Analyze][nova] fallback search failed failureReason={} errorType={} queryHash={} queryLength={}",
                    analyzeFailureReason(failure),
                    analyzeErrorType(failure),
                    SafeRedactor.hashValue(originalQuery),
                    originalQuery.length());
            traceFallbackSearchFailure(originalQuery, failure);
            return Collections.emptyList();
        }
    }

    private SearchLease tryAcquireSearchLease(long deadlineNs, boolean wait) throws InterruptedException {
        Semaphore permits;
        synchronized (searchAdmissionConfigLock) {
            permits = searchAdmissionPermits;
            waitingSearchAdmissions.incrementAndGet();
        }
        try {
            long remainingNs = deadlineNs - System.nanoTime();
            if (remainingNs <= 0L
                    || !permits.tryAcquire(wait ? remainingNs : 0L, TimeUnit.NANOSECONDS)) {
                return null;
            }
            activeSearchLeases.incrementAndGet();
            return new SearchLease(permits, activeSearchLeases);
        } finally {
            waitingSearchAdmissions.decrementAndGet();
        }
    }

    private void resetSearchAdmissionLimit(int requestedLimit) {
        if (requestedLimit < 1 || requestedLimit > 10_000) {
            throw new IllegalArgumentException("invalid_nova_search_admission_limit");
        }
        synchronized (searchAdmissionConfigLock) {
            if (activeSearchLeases.get() != 0 || waitingSearchAdmissions.get() != 0) {
                throw new IllegalStateException("nova_search_admission_in_use");
            }
            searchAdmissionPermits = new Semaphore(requestedLimit, true);
        }
    }

    private static void cancelAndTrace(List<? extends SubmittedWork<?>> submitted, String step,
            long phaseStartedNs, long timeoutMs, boolean timedOut, String query) {
        if (timedOut) {
            traceSubsystemFailure();
        }
        long waitedMs = Math.max(0L, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - phaseStartedNs));
        CancelStats stats = cancelOutstanding(submitted);
        recordWorkerOutcome(stats);
        String cause = timedOut ? "timeout_hard"
                : stats.succeeded() < stats.attempted() ? "cancel_suppressed" : "cancelled_early";
        AnalyzeSearchTimeoutTrace.recordCancelSuppressed(
                "NovaAnalyze", step, cause, timeoutMs, waitedMs, stats.attempted(), stats.succeeded(), query);
    }

    private static CancelStats cancelOutstanding(List<? extends SubmittedWork<?>> submitted) {
        int attempted = 0;
        int succeeded = 0;
        for (SubmittedWork<?> work : submitted) {
            if (work == null || !work.isOutstanding()) {
                continue;
            }
            attempted++;
            try {
                if (work.cancelWithoutInterrupt()) {
                    succeeded++;
                }
            } catch (RuntimeException cancelFailure) {
                traceCancelFailure("", cancelFailure);
            }
        }
        boolean workerUnfinished = submitted.stream()
                .filter(Objects::nonNull)
                .anyMatch(SubmittedWork::workerUnfinished);
        return new CancelStats(attempted, succeeded, workerUnfinished);
    }

    private static void recordWorkerOutcome(CancelStats stats) {
        if (stats == null || stats.attempted() <= 0) {
            return;
        }
        TraceStore.put("nova.search.callerOutcome", "caller_returned");
        TraceStore.put("nova.search.taskCancelRequested", true);
        TraceStore.put("nova.search.workerTermination",
                stats.workerUnfinished() ? "worker_unfinished" : "worker_terminated");
    }

    private static void traceAdmissionFailure(String query, String stage, Throwable error) {
        traceSubsystemError();
        TraceStore.put("nova.search.admission.reason", "executor_saturated");
        TraceStore.put("nova.search.admission.stage",
                SafeRedactor.traceLabelOrFallback(stage, "unknown"));
        TraceStore.put("nova.search.admission.queryHash12", hash12(query));
        TraceStore.put("nova.search.admission.queryLength", query == null ? 0 : query.length());
        if (error != null) {
            TraceStore.put("nova.search.admission.errorType", analyzeErrorType(error));
        }
    }

    private static void traceRoutingPlanFailure(String query, Throwable error) {
        traceSubsystemError();
        TraceStore.put("nova.search.plan.failureReason", "routing_plan_failed");
        TraceStore.put("nova.search.plan.errorType", analyzeErrorType(error));
        TraceStore.put("nova.search.plan.queryHash12", hash12(query));
        TraceStore.put("nova.search.plan.queryLength", query == null ? 0 : query.length());
    }

    private static void traceDeadlineExceeded(String query, String stage, long timeoutMs) {
        traceSubsystemFailure();
        TraceStore.put("nova.search.deadline.reason", "request_deadline_exhausted");
        TraceStore.put("nova.search.deadline.stage",
                SafeRedactor.traceLabelOrFallback(stage, "unknown"));
        TraceStore.put("nova.search.deadline.timeoutMs", Math.max(0L, timeoutMs));
        TraceStore.put("nova.search.deadline.queryHash12", hash12(query));
        TraceStore.put("nova.search.deadline.queryLength", query == null ? 0 : query.length());
    }

    private static void traceSubsystemFailure() {
        TraceStore.put("chat.subsystem.novaAnalyzeTimedOut", true);
    }

    private static void traceSubsystemError() {
        TraceStore.put("chat.subsystem.novaAnalyzeFailed", true);
    }

    private enum WorkerState {
        QUEUED,
        RUNNING,
        FINISHED,
        CANCELLED_BEFORE_START
    }

    private static final class SearchLease implements AutoCloseable {
        private final Semaphore permits;
        private final AtomicInteger activeLeases;
        private final AtomicBoolean closed = new AtomicBoolean();

        private SearchLease(Semaphore permits, AtomicInteger activeLeases) {
            this.permits = permits;
            this.activeLeases = activeLeases;
        }

        @Override
        public void close() {
            if (closed.compareAndSet(false, true)) {
                activeLeases.decrementAndGet();
                permits.release();
            }
        }
    }

    private static final class LeasedTask<T> implements Callable<T> {
        private final Callable<T> delegate;
        private final SearchLease lease;
        private final Thread submittingThread;
        private final long deadlineNs;
        private final ChatRunExecutionContext run = ChatRunExecutionContext.current();
        private final AtomicBoolean inlineExecutionRejected = new AtomicBoolean();
        private final AtomicReference<WorkerState> state =
                new AtomicReference<>(WorkerState.QUEUED);

        private LeasedTask(Callable<T> delegate, SearchLease lease, Thread submittingThread, long deadlineNs) {
            this.delegate = Objects.requireNonNull(delegate);
            this.lease = Objects.requireNonNull(lease);
            this.submittingThread = Objects.requireNonNull(submittingThread);
            this.deadlineNs = deadlineNs;
        }

        @Override
        public T call() throws Exception {
            if (!state.compareAndSet(WorkerState.QUEUED, WorkerState.RUNNING)) {
                throw new CancellationException("nova_search_cancelled_before_start");
            }
            try {
                if (Thread.currentThread() == submittingThread) {
                    inlineExecutionRejected.set(true);
                    throw new RejectedExecutionException("nova_search_inline_execution_rejected");
                }
                if (Thread.currentThread().isInterrupted() || (run != null && run.isCancellationRequested())) {
                    throw new CancellationException("nova_search_cancelled_before_start");
                }
                if (deadlineNs - System.nanoTime() <= 0L) {
                    throw new java.util.concurrent.TimeoutException("nova_search_deadline_before_start");
                }
                return delegate.call();
            } finally {
                state.set(WorkerState.FINISHED);
                lease.close();
            }
        }

        private boolean cancelBeforeStart() {
            if (state.compareAndSet(WorkerState.QUEUED, WorkerState.CANCELLED_BEFORE_START)) {
                lease.close();
                return true;
            }
            return false;
        }

        private boolean isOutstanding() {
            WorkerState current = state.get();
            return current == WorkerState.QUEUED || current == WorkerState.RUNNING;
        }

        private boolean workerUnfinished() {
            return state.get() == WorkerState.RUNNING;
        }

        private boolean inlineExecutionRejected() {
            return inlineExecutionRejected.get();
        }
    }

    private record SubmittedWork<T>(Future<T> future, LeasedTask<T> leasedTask) {
        private boolean cancelWithoutInterrupt() {
            boolean cancelledBeforeStart = leasedTask.cancelBeforeStart();
            return future.cancel(false) || cancelledBeforeStart;
        }

        private boolean isOutstanding() {
            return leasedTask.isOutstanding();
        }

        private boolean workerUnfinished() {
            return leasedTask.workerUnfinished();
        }
    }

    private record CancelStats(int attempted, int succeeded, boolean workerUnfinished) {
    }

    private static int metaInt(Map<String, Object> meta, String key, int defaultValue) {
        if (meta == null || key == null) {
            return defaultValue;
        }
        Object v = meta.get(key);
        if (v == null) {
            return defaultValue;
        }
        if (v instanceof Number n) {
            if (!Double.isFinite(n.doubleValue())) {
                traceMetaIntParseFallback(key, new NumberFormatException("non-finite"));
                return defaultValue;
            }
            return n.intValue();
        }
        try {
            String s = String.valueOf(v).trim();
            if (s.isEmpty()) {
                return defaultValue;
            }
            return Integer.parseInt(s);
        } catch (NumberFormatException parseError) {
            traceMetaIntParseFallback(key, parseError);
            return defaultValue;
        }
    }

    private int safeTuneTopK(int baseTopK, SearchPolicyDecision decision, String query) {
        try {
            return searchPolicyEngine.tuneTopK(baseTopK, decision);
        } catch (Exception e) {
            traceSearchPolicyFailure(query, "tuneTopK", e);
            return baseTopK;
        }
    }

    private int safeTunePlannerMax(int basePlannerMax, SearchPolicyDecision decision, String query) {
        try {
            return searchPolicyEngine.tunePlannerMaxQueries(basePlannerMax, decision);
        } catch (Exception e) {
            traceSearchPolicyFailure(query, "tunePlannerMax", e);
            return basePlannerMax;
        }
    }

    private List<String> safeApplyPolicy(List<String> basePlan, String query, SearchPolicyDecision decision) {
        try {
            return searchPolicyEngine.apply(basePlan, query, decision);
        } catch (Exception e) {
            traceSearchPolicyFailure(query, "apply", e);
            return basePlan;
        }
    }

    private static void traceSearchPolicyFailure(String query, String stage, Throwable error) {
        TraceStore.put("web.analyze.searchPolicy.failed", true);
        TraceStore.put("web.analyze.searchPolicy.stage", SafeRedactor.traceLabelOrFallback(stage, "unknown"));
        TraceStore.put("web.analyze.searchPolicy.failureReason", analyzeFailureReason(error));
        TraceStore.put("web.analyze.searchPolicy.errorType", analyzeErrorType(error));
        TraceStore.put("web.analyze.searchPolicy.queryHash12", hash12(query));
        TraceStore.put("web.analyze.searchPolicy.queryLength", query == null ? 0 : query.length());
    }

    private static void traceInterruptedPoll(String query, Throwable error) {
        TraceStore.put("web.await.analyze.interrupted", true);
        TraceStore.put("web.await.analyze.interrupted.reason", analyzeFailureReason(error));
        TraceStore.put("web.await.analyze.interrupted.errorType", analyzeErrorType(error));
        TraceStore.put("web.await.analyze.interrupted.queryHash12", hash12(query));
        TraceStore.put("web.await.analyze.interrupted.queryLength", query == null ? 0 : query.length());
    }

    private static void traceMetaIntParseFallback(String key, Throwable error) {
        TraceStore.put("web.analyze.metaInt.parseFallback", true);
        TraceStore.put("web.analyze.metaInt.parseFallback.key",
                SafeRedactor.traceLabelOrFallback(key, "unknown"));
        TraceStore.put("web.analyze.metaInt.parseFallback.errorType", "invalid_number");
    }

    private static void traceFallbackSearchFailure(String query, Throwable error) {
        traceSubsystemError();
        TraceStore.put("web.analyze.fallbackSearch.failed", true);
        TraceStore.put("web.analyze.fallbackSearch.failureReason", analyzeFailureReason(error));
        TraceStore.put("web.analyze.fallbackSearch.errorType", analyzeErrorType(error));
        TraceStore.put("web.analyze.fallbackSearch.queryHash12", hash12(query));
        TraceStore.put("web.analyze.fallbackSearch.queryLength", query == null ? 0 : query.length());
    }

    private static void tracePlannedSearchFailure(String query, Throwable error) {
        traceSubsystemError();
        TraceStore.put("web.analyze.plannedSearch.failed", true);
        TraceStore.put("web.analyze.plannedSearch.failureReason", analyzeFailureReason(error));
        TraceStore.put("web.analyze.plannedSearch.errorType", analyzeErrorType(error));
        TraceStore.put("web.analyze.plannedSearch.queryHash12", hash12(query));
        TraceStore.put("web.analyze.plannedSearch.queryLength", query == null ? 0 : query.length());
    }

    private static void tracePartialSearchFailure(String query, Throwable error) {
        traceSubsystemFailure();
        TraceStore.put("web.analyze.partialSearch.failed", true);
        TraceStore.put("web.analyze.partialSearch.failureReason", analyzeFailureReason(error));
        TraceStore.put("web.analyze.partialSearch.errorType", analyzeErrorType(error));
        TraceStore.put("web.analyze.partialSearch.queryHash12", hash12(query));
        TraceStore.put("web.analyze.partialSearch.queryLength", query == null ? 0 : query.length());
    }

    private static void traceCancelFailure(String query, Throwable error) {
        TraceStore.put("web.await.analyze.cancelFailure", true);
        TraceStore.put("web.await.analyze.cancelFailure.reason", analyzeFailureReason(error));
        TraceStore.put("web.await.analyze.cancelFailure.errorType", analyzeErrorType(error));
        TraceStore.put("web.await.analyze.cancelFailure.queryHash12", hash12(query));
        TraceStore.put("web.await.analyze.cancelFailure.queryLength", query == null ? 0 : query.length());
    }

    private static String hash12(String value) {
        String hash = SafeRedactor.hash12(value);
        if (hash == null || hash.isBlank()) {
            return "";
        }
        return hash.length() <= 12 ? hash : hash.substring(0, 12);
    }

    private Optional<List<String>> tryFlattenBraveJson(String raw, int max) {
        if (raw == null || raw.isBlank()) {
            return Optional.empty();
        }
        String cleaned = stripCodeFence(raw);
        if (!looksLikeBraveJson(cleaned)) {
            return Optional.empty();
        }
        try {
            List<String> flattened = flattenBraveJson(cleaned, max);
            return (flattened == null || flattened.isEmpty()) ? Optional.empty() : Optional.of(flattened);
        } catch (Exception e) {
            // Only warn for JSON-looking payloads.
            log.warn("[AnalyzeWebSearchRetriever][nova] Failed to flatten Brave JSON snippet failureReason={} errorType={} snippetHash={} snippetLength={}",
                    analyzeFailureReason(e),
                    analyzeErrorType(e),
                    SafeRedactor.hashValue(cleaned),
                    cleaned.length());
            return Optional.empty();
        }
    }

    private boolean looksLikeBraveJson(String s) {
        if (s == null) return false;
        String trimmed = s.trim();
        return trimmed.startsWith("{")
                && trimmed.contains("\"web\"")
                && trimmed.contains("\"results\"");
    }

    private List<String> flattenBraveJson(String json, int max) throws IOException {
        JsonNode root = objectMapper.readTree(json);
        JsonNode results = root.path("web").path("results");
        List<String> out = new ArrayList<>();
        if (results.isArray()) {
            for (JsonNode node : results) {
                String title = node.path("title").asText("");
                String desc = node.path("description").asText("");
                String url = node.path("url").asText("");

                StringBuilder sb = new StringBuilder();
                if (!title.isBlank()) sb.append("Title: ").append(title.trim()).append("\n");
                if (!desc.isBlank()) sb.append(desc.trim()).append("\n");
                if (!url.isBlank()) sb.append("URL: ").append(url.trim());

                String snippet = sb.toString().trim();
                if (!snippet.isBlank()) {
                    out.add(snippet);
                }
                if (out.size() >= max) {
                    break;
                }
            }
        }
        return out;
    }

    private static String analyzeFailureReason(Throwable error) {
        Throwable cause = error;
        for (int depth = 0; cause != null && depth < 8; depth++, cause = cause.getCause()) {
            if (cause instanceof WebClientResponseException response) {
                int status = response.getStatusCode().value();
                if (status == 429) {
                    return "rate_limited";
                }
                if (status == 401 || status == 403) {
                    return "auth_failure";
                }
            }
            if (cause instanceof EOFException || cause instanceof ClosedChannelException
                    || cause instanceof PrematureCloseException) {
                return "transport_closed";
            }
            if (cause instanceof RejectedExecutionException) {
                return "executor_saturated";
            }
        }
        Throwable root = rootCause(error);
        String type = root == null ? "" : root.getClass().getSimpleName().toLowerCase(Locale.ROOT);
        if (type.contains("timeout")) {
            return "timeout";
        }
        if (type.contains("interrupted") || type.contains("cancellation")) {
            return "cancelled";
        }
        return "exception";
    }

    private static String analyzeErrorType(Throwable error) {
        Throwable root = rootCause(error);
        if (root instanceof InterruptedException || root instanceof java.util.concurrent.CancellationException) {
            return "cancelled";
        }
        String type = root == null ? "unknown" : root.getClass().getSimpleName();
        return SafeRedactor.traceLabelOrFallback(type, "unknown");
    }

    private static Throwable rootCause(Throwable error) {
        Throwable cur = error;
        for (int i = 0; i < 8 && cur != null && cur.getCause() != null; i++) {
            cur = cur.getCause();
        }
        return cur;
    }

    private static String stripCodeFence(String s) {
        String trimmed = (s == null) ? "" : s.trim();
        if (trimmed.startsWith("```")) {
            int firstNewline = trimmed.indexOf('\n');
            if (firstNewline > 0) {
                trimmed = trimmed.substring(firstNewline + 1);
            }
        }
        if (trimmed.endsWith("```")) {
            int lastFence = trimmed.lastIndexOf("```");
            if (lastFence >= 0) {
                trimmed = trimmed.substring(0, lastFence).trim();
            }
        }
        return trimmed;
    }

    private String extractUrl(String snippet) {
        if (snippet == null) {
            return null;
        }
        String s = snippet;

        Matcher sourceLine = SOURCE_LINE.matcher(s);
        if (sourceLine.find()) {
            String source = HtmlTextUtil.normalizeUrl(sourceLine.group(1).strip());
            String clean = cleanupUrl(source);
            return clean != null ? clean : source;
        }

        int idx = s.indexOf("URL:");
        if (idx >= 0) {
            String rest = s.substring(idx + 4).trim();
            int newline = rest.indexOf('\n');
            if (newline >= 0) {
                rest = rest.substring(0, newline);
            }
            return cleanupUrl(rest);
        }

        Matcher m1 = HREF_DQ.matcher(s);
        if (m1.find()) {
            return cleanupUrl(m1.group(1));
        }
        Matcher m2 = HREF_SQ.matcher(s);
        if (m2.find()) {
            return cleanupUrl(m2.group(1));
        }

        Matcher m3 = BARE_URL.matcher(s);
        if (m3.find()) {
            return cleanupUrl(m3.group(1));
        }

        return null;
    }

    private static String cleanupUrl(String url) {
        if (url == null) return null;
        String u = url.trim();
        // strip trailing punctuation common in logs/markdown
        while (!u.isEmpty()) {
            char c = u.charAt(u.length() - 1);
            if (c == ')' || c == ']' || c == '}' || c == '>' || c == '.' || c == ',' || c == ';') {
                u = u.substring(0, u.length() - 1).trim();
                continue;
            }
            break;
        }
        if (u.length() < 8) return null;
        if (!u.toLowerCase(Locale.ROOT).startsWith("http")) return null;
        return u;
    }
}
