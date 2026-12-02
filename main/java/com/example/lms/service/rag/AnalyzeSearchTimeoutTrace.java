package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;

import java.util.LinkedHashMap;
import java.util.Map;

public final class AnalyzeSearchTimeoutTrace {
    private AnalyzeSearchTimeoutTrace() {
    }

    public static void recordCancelSuppressed(
            String engine,
            long timeoutMs,
            int cancelAttempted,
            int cancelSucceeded,
            String query) {
        // Legacy callers supply a timeout budget but no elapsed measurement.
        recordCancelSuppressed(engine, "planner_search", "timeout_hard", timeoutMs, 0L,
                cancelAttempted, cancelSucceeded, query);
    }

    public static void recordCancelSuppressed(
            String engine,
            String step,
            String cause,
            long timeoutMs,
            long waitedMs,
            int cancelAttempted,
            int cancelSucceeded,
            String query) {
        if (cancelAttempted <= 0) {
            return;
        }
        String safeStep = SafeRedactor.traceLabelOrFallback(step, "planner_search");
        String safeCause = SafeRedactor.traceLabelOrFallback(cause, "cancel_suppressed");
        long safeTimeoutMs = Math.max(0L, timeoutMs);
        long safeWaitedMs = Math.max(0L, waitedMs);
        boolean timedOut = "timeout_hard".equals(safeCause);
        TraceStore.inc("web.await.cancelSuppressed", cancelAttempted);
        TraceStore.put("web.await.cancelSuppressed.reason", safeCause);
        TraceStore.put("web.await.analyze.cancelAttempted", cancelAttempted);
        TraceStore.put("web.await.analyze.cancelSucceeded", Math.max(0, cancelSucceeded));
        TraceStore.put("web.await.analyze.timeoutMs", safeTimeoutMs);
        TraceStore.put("web.await.analyze.waitedMs", safeWaitedMs);
        TraceStore.put("web.await.analyze.queryHash12", SafeRedactor.hash12(query));

        Map<String, Object> event = new LinkedHashMap<>();
        event.put("seq", TraceStore.inc("web.await.events.seq"));
        event.put("stage", timedOut ? "hard" : "cancel");
        event.put("engine", SafeRedactor.traceLabelOrFallback(engine, "Analyze"));
        event.put("step", safeStep);
        event.put("cause", safeCause);
        event.put("timeoutMs", safeTimeoutMs);
        event.put("waitedMs", safeWaitedMs);
        event.put("skip", true);
        event.put("timeout", timedOut);
        event.put("softTimeout", false);
        event.put("hardTimeout", timedOut);
        event.put("nonOk", true);
        event.put("cancelSuppressed", true);
        event.put("cancelAttempted", cancelAttempted);
        event.put("cancelSucceeded", Math.max(0, cancelSucceeded));
        event.put("queryHash12", SafeRedactor.hash12(query));
        TraceStore.append("web.await.events", event);
        TraceStore.put("web.await.events.count", TraceStore.getLong("web.await.events.seq"));
    }
}
