package ai.abandonware.nova.orch.aop;

import ai.abandonware.nova.orch.web.RateLimitBackoffCoordinator;
import com.example.lms.search.TraceStore;
import org.springframework.beans.factory.ObjectProvider;

import javax.annotation.Nullable;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import static ai.abandonware.nova.orch.aop.WebFailSoftTraceValues.castList;
import static ai.abandonware.nova.orch.aop.WebFailSoftTraceValues.firstNonNull;
import static ai.abandonware.nova.orch.aop.WebFailSoftTraceValues.stringOrNull;
import static ai.abandonware.nova.orch.aop.WebFailSoftTraceValues.toLong;

/** Converts search await outcomes into trace summaries and reconciles provider cooldowns. */
final class SearchAwaitBackoffPolicy {
    private SearchAwaitBackoffPolicy() {}

    static void publish(ObjectProvider<RateLimitBackoffCoordinator> backoffCoordinatorProvider) {
        summarizeAwaitEventsForTrace();
        applyBackoff(backoffCoordinatorProvider);
    }

    /**
     * Operational normalization: reclassify scheduler/intentional-cancel await
     * events as SOFT.
     *
     * <p>
     * In production traces we often see a mix of real provider failures (timeouts)
     * and
     * orchestration-side decisions (budget exhaustion) or cancellations
     * (interrupt/cancel).
     * Those should not be treated as <em>hard</em> provider failures; otherwise
     * breaker/fail-soft
     * logic gets noisy and can cascade.
     * </p>
     *
     * <p>
     * This method only mutates trace events (no behavior changes). Fail-soft by
     * design.
     * </p>
     */
    private static void normalizeAwaitEventsForOps(@Nullable List<Map<String, Object>> list) {
        if (list == null || list.isEmpty()) {
            return;
        }
        for (Map<String, Object> ev : list) {
            if (ev == null) {
                continue;
            }

            String stageS = stringOrNull(firstNonNull(ev.get("stage"), ev.get("kind")));
            String causeS = stringOrNull(firstNonNull(ev.get("cause"), ev.get("reason"), ev.get("status")));
            String errS = stringOrNull(ev.get("err"));

            if (causeS == null) {
                causeS = "";
            }
            String causeLower = causeS.trim().toLowerCase(Locale.ROOT);
            if (causeLower.startsWith("skip_")) {
                // Already classified as an intentional skip.
                continue;
            }

            String errLower = (errS == null) ? "" : errS.trim().toLowerCase(Locale.ROOT);

            boolean isBudgetExhausted = "budget_exhausted".equals(causeLower);
            boolean isInterrupted = "interrupted".equals(causeLower) || errLower.contains("interrupted");
            boolean isCanceled = causeLower.contains("cancel") || errLower.contains("cancel");
            boolean isIntentionalCancel = isInterrupted || isCanceled;

            // Reclassify only when the original stage is hard (or missing). Do not touch
            // soft.
            boolean wasHard = (stageS == null || stageS.isBlank() || "hard".equalsIgnoreCase(stageS));

            if (wasHard && (isBudgetExhausted || isIntentionalCancel)) {
                try {
                    ev.put("stage", "soft");
                    // These are not provider faults; avoid inflating nonOk counts.
                    ev.put("nonOk", false);
                    // Ensure skip is false so the UI still shows them (some renderers hide skip).
                    ev.put("skip", false);

                    if (isBudgetExhausted) {
                        // Keep cause as-is.
                        TraceStore.inc("web.await.reclassify.budget_exhausted.soft");
                    } else {
                        // Preserve the original cause for debugging.
                        if (!causeLower.equals("intentional_cancel")) {
                            ev.putIfAbsent("causeRaw", causeS);
                        }
                        ev.put("cause", "intentional_cancel");
                        TraceStore.inc("web.await.reclassify.intentional_cancel.soft");
                    }
                } catch (Exception ignore) {
                    WebFailSoftTraceSuppressions.trace("awaitEvents.normalizeEvent", ignore);
                }
            }
        }
    }

    private static void summarizeAwaitEventsForTrace() {
        try {
            List<Map<String, Object>> list = null;
            try {
                Object raw = TraceStore.get("web.await.events");
                list = castList(raw);
            } catch (Exception ignore) {
                WebFailSoftTraceSuppressions.trace("awaitEvents.castList", ignore);
                list = null;
            }

            try {
                normalizeAwaitEventsForOps(list);
            } catch (Exception ignore) {
                WebFailSoftTraceSuppressions.trace("awaitEvents.normalizeOps", ignore);
            }

            Map<String, Object> skippedCtx = new LinkedHashMap<>();
            Map<String, Object> ctx = null;
            try {
                ctx = TraceStore.context();
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("awaitEvents.contextRead", ignore);
                ctx = null;
            }
            if (ctx != null && !ctx.isEmpty()) {
                for (Map.Entry<String, Object> e : ctx.entrySet()) {
                    if (e == null || e.getKey() == null) {
                        continue;
                    }
                    String key = e.getKey();
                    if (key.startsWith("web.await.skipped.")
                            && (key.endsWith(".count")
                                    || key.endsWith(".last")
                                    || key.endsWith(".last.engine")
                                    || key.endsWith(".last.reason")
                                    || key.endsWith(".last.step"))) {
                        skippedCtx.put(key, e.getValue());
                    }
                    if ("web.await.skipped.last".equals(key)
                            || "web.await.skipped.last.engine".equals(key)
                            || "web.await.skipped.last.reason".equals(key)
                            || "web.await.skipped.last.step".equals(key)) {
                        skippedCtx.put(key, e.getValue());
                    }
                }
            }

            Map<String, Object> summary = WebAwaitEventsSummary.buildTraceEntries(list, skippedCtx);
            for (Map.Entry<String, Object> e : summary.entrySet()) {
                if (e != null && e.getKey() != null) {
                    TraceStore.put(e.getKey(), e.getValue());
                }
            }
        } catch (Throwable ignore) {
            WebFailSoftTraceSuppressions.trace("webFailSoft.preflightBraveBackoff", ignore);
        }
    }

    /**
     * Ops stabilization: when Hybrid join emits repeated hard timeouts (typically
     * Naver),
     * apply a small provider-level cooldown so follow-up web-failsoft extra calls
     * don't
     * repeatedly starve the budget and force the other provider into timeoutMs=0.
     *
     * <p>
     * Important: we treat budget_exhausted as a budget signal (not provider
     * health),
     * so we do NOT push Brave into cooldown when we only observe budget exhaustion.
     */
    private static void applyBackoff(ObjectProvider<RateLimitBackoffCoordinator> backoffCoordinatorProvider) {
        RateLimitBackoffCoordinator backoff = null;
        try {
            backoff = (backoffCoordinatorProvider == null) ? null : backoffCoordinatorProvider.getIfAvailable();
        } catch (Throwable ignore) {
            WebFailSoftTraceSuppressions.trace("providerBackoff.providerLookup", ignore);
            backoff = null;
        }
        if (backoff == null) {
            return;
        }

        try {
            long naverAwaitTimeout = getAnyLong(
                    "web.await.events.summary.engine.Naver.cause.await_timeout.count",
                    "web.await.events.summary.engine.Naver.cause.awaitTimeout.count");

            long braveAwaitTimeout = getAnyLong(
                    "web.await.events.summary.engine.Brave.cause.await_timeout.count",
                    "web.await.events.summary.engine.Brave.cause.awaitTimeout.count");

            long naverAwaitDetected = 0L;
            try {
                naverAwaitDetected = toLong(TraceStore.get("web.failsoft.rateLimitBackoff.naver.awaitTimeoutDetected"));
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("providerBackoff.naverAwaitDetected", ignore);
                naverAwaitDetected = 0L;
            }

            try {
                TraceStore.put("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledApplyTimes", 0);
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("providerBackoff.naverResetTrace", ignore);
            }

            if (naverAwaitTimeout > 0L && naverAwaitDetected < naverAwaitTimeout) {
                // await_timeout is a timebox/await-stage outcome (budget governance), not a
                // provider-level hard timeout. Keep the backoff shallow to avoid 10s-level
                // skip cascades.
                long delta = naverAwaitTimeout - naverAwaitDetected;
                int applyTimes = (int) Math.min(delta, 4L);
                for (int i = 0; i < applyTimes; i++) {
                    backoff.recordFailure(
                            RateLimitBackoffCoordinator.PROVIDER_NAVER,
                            RateLimitBackoffCoordinator.FailureKind.AWAIT_TIMEOUT,
                            "await_timeout",
                            "await_summary_delta=" + delta + ", i=" + i);
                }
                try {
                    TraceStore.put("web.failsoft.rateLimitBackoff.naver.awaitTimeoutDetected", naverAwaitTimeout);
                    TraceStore.put("web.failsoft.rateLimitBackoff.naver.awaitTimeoutApplied", true);
                    TraceStore.put("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledDelta", delta);
                    TraceStore.put("web.failsoft.rateLimitBackoff.naver.awaitTimeoutReconciledApplyTimes", applyTimes);
                } catch (Throwable ignore) {
                    WebFailSoftTraceSuppressions.trace("providerBackoff.naverAwaitReconcileTrace", ignore);
                }
            }

            long braveAwaitDetected = 0L;
            try {
                braveAwaitDetected = toLong(TraceStore.get("web.failsoft.rateLimitBackoff.brave.awaitTimeoutDetected"));
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("providerBackoff.braveAwaitDetected", ignore);
                braveAwaitDetected = 0L;
            }

            try {
                TraceStore.put("web.failsoft.rateLimitBackoff.brave.awaitTimeoutReconciledApplyTimes", 0);
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("providerBackoff.braveResetTrace", ignore);
            }

            if (braveAwaitTimeout > 0L && braveAwaitDetected < braveAwaitTimeout) {
                long delta = braveAwaitTimeout - braveAwaitDetected;
                int applyTimes = (int) Math.min(delta, 4L);
                for (int i = 0; i < applyTimes; i++) {
                    backoff.recordFailure(
                            RateLimitBackoffCoordinator.PROVIDER_BRAVE,
                            RateLimitBackoffCoordinator.FailureKind.AWAIT_TIMEOUT,
                            "await_timeout",
                            "await_summary_delta=" + delta + ", i=" + i);
                }
                try {
                    TraceStore.put("web.failsoft.rateLimitBackoff.brave.awaitTimeoutDetected", braveAwaitTimeout);
                    TraceStore.put("web.failsoft.rateLimitBackoff.brave.awaitTimeoutApplied", true);
                    TraceStore.put("web.failsoft.rateLimitBackoff.brave.awaitTimeoutReconciledDelta", delta);
                    TraceStore.put("web.failsoft.rateLimitBackoff.brave.awaitTimeoutReconciledApplyTimes", applyTimes);
                } catch (Throwable ignore) {
                    WebFailSoftTraceSuppressions.trace("providerBackoff.braveAwaitReconcileTrace", ignore);
                }
            }

            // Cancellation / interrupt residue → keep it shallow to avoid poison cascades.
            for (String[] providerSpec : List.of(new String[] { "SerpApi", "serpapi" },
                    new String[] { "Tavily", "tavily" })) {
                String engine = providerSpec[0];
                String provider = providerSpec[1];
                long awaitTimeout = getAnyLong(
                        "web.await.events.summary.engine." + engine + ".cause.await_timeout.count",
                        "web.await.events.summary.engine." + engine + ".cause.awaitTimeout.count");
                long detected = 0L;
                try {
                    detected = toLong(TraceStore.get("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutDetected"));
                } catch (Throwable ignore) {
                    WebFailSoftTraceSuppressions.trace("providerBackoff." + provider + "AwaitDetected", ignore);
                    detected = 0L;
                }

                try {
                    TraceStore.put("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutReconciledApplyTimes", 0);
                } catch (Throwable ignore) {
                    WebFailSoftTraceSuppressions.trace("providerBackoff." + provider + "ResetTrace", ignore);
                }

                if (awaitTimeout > 0L && detected < awaitTimeout) {
                    long delta = awaitTimeout - detected;
                    int applyTimes = (int) Math.min(delta, 4L);
                    for (int i = 0; i < applyTimes; i++) {
                        backoff.recordFailure(
                                provider,
                                RateLimitBackoffCoordinator.FailureKind.AWAIT_TIMEOUT,
                                "await_timeout",
                                "await_summary_delta=" + delta + ", i=" + i);
                    }
                    try {
                        TraceStore.put("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutDetected", awaitTimeout);
                        TraceStore.put("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutApplied", true);
                        TraceStore.put("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutReconciledDelta", delta);
                        TraceStore.put("web.failsoft.rateLimitBackoff." + provider + ".awaitTimeoutReconciledApplyTimes", applyTimes);
                    } catch (Throwable ignore) {
                        WebFailSoftTraceSuppressions.trace("providerBackoff." + provider + "AwaitReconcileTrace", ignore);
                    }
                }
            }

            String waited0Engines = stringOrNull(
                    TraceStore.get("web.await.events.summary.intentional_cancel.waitedMs0.engines"));
            markAwaitCancelledNoBreaker(waited0Engines, "Naver", RateLimitBackoffCoordinator.PROVIDER_NAVER);
            markAwaitCancelledNoBreaker(waited0Engines, "Brave", RateLimitBackoffCoordinator.PROVIDER_BRAVE);
        } catch (Throwable ignore) {
            WebFailSoftTraceSuppressions.trace("providerBackoff.applySummary", ignore);
        }
    }

    private static void markAwaitCancelledNoBreaker(String waited0Engines, String engineLabel, String provider) {
        if (waited0Engines == null || engineLabel == null || provider == null
                || !waited0Engines.contains(engineLabel)) {
            return;
        }
        String p = provider.trim().toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9_.-]+", "_");
        try {
            TraceStore.inc("web.failsoft.cancelled." + p + ".count");
            TraceStore.put("web.failsoft.cancelled." + p + ".lastType", "await_summary");
            TraceStore.put("web.failsoft.cancelled." + p + ".source", "await_summary");
            TraceStore.put("web.failsoft.rateLimitBackoff." + p + ".last.kind", "CANCELLED_NO_BREAKER");
            TraceStore.put("web.failsoft.rateLimitBackoff." + p + ".last.provider", p);
            TraceStore.put("web.failsoft.rateLimitBackoff." + p + ".last.cancelled", true);
            TraceStore.put("web.failsoft.rateLimitBackoff." + p + ".last.source", "await_summary");
            TraceStore.put("web.failsoft.rateLimitBackoff." + p + ".last.tsMs", System.currentTimeMillis());
        } catch (Throwable ignore) {
            WebFailSoftTraceSuppressions.trace("providerBackoff.cancelledTrace", ignore);
        }
    }

    private static long getAnyLong(String... keys) {
        if (keys == null) {
            return 0L;
        }
        for (String k : keys) {
            if (k == null || k.isBlank()) {
                continue;
            }
            try {
                long v = toLong(TraceStore.get(k));
                if (v > 0L) {
                    return v;
                }
            } catch (Throwable ignore) {
                WebFailSoftTraceSuppressions.trace("providerBackoff.getAnyLong", ignore);
            }
        }
        return 0L;
    }
}
