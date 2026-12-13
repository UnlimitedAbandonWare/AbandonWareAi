package com.example.lms.g2.agent;

import ai.abandonware.nova.orch.web.brave.BraveRateLimitState;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.search.TraceStore;
import com.example.lms.service.web.BraveSearchProperties;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.time.LocalDate;
import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

/**
 * Fetches internal G2 web evidence through the configured Brave service.
 * <p>The shared service owns credentials, quota reservations, adaptive QPS and
 * HTTP cooldowns. Only request-scoped budget/expansion controls change here;
 * concurrent Meta requests retain their existing provider behavior.
 */
@Component
public class G2BraveEvidenceSource implements G2EvidenceSource {
    private static final Logger log = LoggerFactory.getLogger(G2BraveEvidenceSource.class);
    private static final int MAX_ITEMS = 20;
    private static final int MAX_SNIPPET_CHARS = 600;
    // Leave the final monthly credit available for the existing chat path.
    private static final int MONTHLY_RESERVE = 1;
    private final BraveSearchService brave;
    private final BraveSearchProperties properties;
    private final BraveRateLimitState rateLimitState;
    private final ContextAwareExecutorService executor;

    /** Reuses the configured provider and bounded search I/O pool; creates no worker pool. */
    public G2BraveEvidenceSource(BraveSearchService brave, BraveSearchProperties properties,
                                 BraveRateLimitState rateLimitState,
                                 @Qualifier("searchIoExecutor") ExecutorService executor) {
        this.brave = brave;
        this.properties = properties;
        this.rateLimitState = rateLimitState;
        this.executor = executor instanceof ContextAwareExecutorService contextual
                ? contextual : new ContextAwareExecutorService(executor);
    }

    /** Returns the stable source name used by G2 pipeline diagnostics. */
    @Override
    public String name() {
        return "brave";
    }

    /**
     * Fetches at most 20 sanitized items, with one Brave service invocation and no retry.
     * @param query Korean or other user query; null/blank skips the provider
     * @param maxItems maximum returned items; nonpositive skips the provider
     * @param budget total wait including executor admission; null/nonpositive skips
     * @return immutable web evidence, or an empty list on admission/provider failure
     */
    @Override
    public List<G2Evidence> fetch(String query, int maxItems, Duration budget) {
        Future<BraveSearchResult> task = null;
        TimeBudget child = null;
        try {
            if (query == null || query.isBlank() || maxItems <= 0 || budget == null
                    || budget.isNegative() || budget.isZero()) {
                return empty("g2_invalid_request", "none");
            }
            long budgetMs = budget.toMillis();
            TimeBudget parent = TimeBudgetContext.get();
            if (parent != null) budgetMs = Math.min(budgetMs, parent.remainingMillis());
            if (budgetMs <= 0 || Thread.currentThread().isInterrupted()) {
                return empty("g2_budget_exhausted", "none");
            }
            child = new TimeBudget(budgetMs);
            String skip = admissionReason();
            if (skip != null) return empty(skip, "none");
            int limit = Math.min(maxItems, MAX_ITEMS);
            TimeBudget requestBudget = child;
            task = executor.submitCancellable(() -> searchOnce(query, limit, requestBudget), null);
            BraveSearchResult result = task.get(child.remainingMillis(), TimeUnit.MILLISECONDS);
            return toEvidence(result, limit);
        } catch (InterruptedException interrupted) {
            // fail-soft: preserve caller cancellation and cancel only this source's task.
            Thread.currentThread().interrupt();
            return empty("g2_interrupted", "InterruptedException");
        } catch (TimeoutException timeout) {
            return empty("g2_timeout", "TimeoutException");
        } catch (RejectedExecutionException rejected) {
            return empty("g2_executor_busy", "RejectedExecutionException");
        } catch (ExecutionException failed) {
            return empty("g2_provider_error", failed.getCause() == null
                    ? "ExecutionException" : failed.getCause().getClass().getSimpleName());
        } catch (RuntimeException failed) {
            // fail-soft: never include exception messages, queries, snippets or credentials.
            return empty("g2_provider_error", failed.getClass().getSimpleName());
        } finally {
            if (child != null) child.cancel();
            if (task != null && !task.isDone()) task.cancel(true);
        }
    }

    private String admissionReason() {
        brave.resetQuotaForMonthRollover(LocalDate.now());
        boolean baseReady = brave.hasIndependentKeyLanes()
                && !rateLimitState.forLane("base").isBlocked(System.currentTimeMillis());
        if (!baseReady && brave.isQuotaExhausted()) return "brave_quota";
        if (!brave.isEnabled()) return "g2_provider_disabled";
        if (!baseReady && properties.monthlyQuota() > 0 && brave.monthlyRemaining().get() <= MONTHLY_RESERVE) {
            return "g2_quota_low";
        }
        if (brave.isCoolingDown()) return "g2_cooldown";
        String targetLane = (baseReady && (brave.isQuotaExhausted()
                || (properties.monthlyQuota() > 0 && brave.monthlyRemaining().get() <= MONTHLY_RESERVE)))
                ? "base" : brave.selectedKeyLane();
        BraveRateLimitState selected = brave.hasIndependentKeyLanes()
                ? rateLimitState.forLane(targetLane) : rateLimitState;
        return selected.isBlocked(System.currentTimeMillis()) ? "g2_rate_limited" : null;
    }

    private BraveSearchResult searchOnce(String query, int limit, TimeBudget budget) {
        if (budget.expired() || Thread.currentThread().isInterrupted()) {
            return BraveSearchResult.disabled(0);
        }
        if (admissionReason() != null) return BraveSearchResult.disabled(0);
        TimeBudget previousBudget = TimeBudgetContext.scopedBudget();
        Object previousRoute = TraceStore.get("web.boundedRoute");
        try {
            TimeBudgetContext.set(budget);
            // Existing service switch prevents adaptive query fanout, including true-zero results.
            TraceStore.put("web.boundedRoute", true);
            return brave.searchWithMetaPreservingFreeReserve(query, limit, MONTHLY_RESERVE);
        } finally {
            TraceStore.put("web.boundedRoute", previousRoute);
            if (previousBudget == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previousBudget);
        }
    }

    private List<G2Evidence> toEvidence(BraveSearchResult result, int limit) {
        if (result == null) return empty("g2_provider_empty", "none");
        if (result.status() != BraveSearchResult.Status.OK) {
            return empty("g2_" + result.status().name().toLowerCase(java.util.Locale.ROOT), "none");
        }
        List<String> snippets = result.snippets() == null ? List.of() : result.snippets();
        var mapped = snippets.stream().filter(s -> s != null && !s.isBlank())
                .limit(limit).map(G2BraveEvidenceSource::mapSnippet).toList();
        // Provider text is untrusted; only the shared sanitizer can promote it to evidence.
        var evidence = G2EvidenceSanitizer.sanitize(mapped, limit, MAX_SNIPPET_CHARS);
        log.info("[AWX][api-spend] why={} provider=brave errorClass=none",
                evidence.isEmpty() ? "g2_web_empty" : "g2_web_evidence");
        return List.copyOf(evidence);
    }

    private static G2Evidence mapSnippet(String raw) {
        int urlStart = raw.lastIndexOf("\nURL: ");
        String url = "";
        String text = raw;
        if (urlStart >= 0) {
            url = raw.substring(urlStart + 6).strip();
            text = raw.substring(0, urlStart).strip();
        } else if (raw.startsWith("URL: ")) {
            url = raw.substring(5).strip();
            text = "";
        }
        int titleEnd = text.indexOf('\n');
        String title = titleEnd >= 0 ? text.substring(0, titleEnd) : "";
        String snippet = titleEnd >= 0 ? text.substring(titleEnd + 1).strip() : text;
        return new G2Evidence("web", title, url, snippet, 0.0d);
    }

    private static List<G2Evidence> empty(String reason, String errorClass) {
        log.info("[AWX][api-spend] why={} provider=brave errorClass={}", reason, errorClass);
        return List.of();
    }
}
