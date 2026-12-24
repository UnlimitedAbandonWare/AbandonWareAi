package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.service.chat.ChatRunExecutionContext;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

final class ChatWorkflowRequestTraceEnvelope {
    private static final String PREFETCH = "chat.workflow.controllerPrefetch.internal";
    private static final String OPENAI_RESPONSES_RUNS = "web.openai.attempt.runs";
    private static final String WEB_AWAIT_EVENTS = "web.await.events";
    private static final String OPENAI_ADMITTED = "web.openai.admitted";
    private static final Set<String> COUNT_FIELDS = Set.of("rawSize", "rawCount", "parsedCount", "returnedCount",
            "afterBlockedCount", "afterStrictCount", "formattedBeforeDedupCount", "afterDedupCount", "afterFilterCount");
    private static final Set<String> FAILURE_CLASSES = Set.of("NONE", "OK", "UNKNOWN", "TRUE_ZERO", "FILTER_ZERO",
            "AUTH_OR_CONFIG", "TIMEOUT_OR_BUDGET", "PROVIDER_ERROR", "BREAKER_OR_COOLDOWN", "LOCAL_ADMISSION",
            "CANCELLED_NEUTRAL", "CLIENT_CANCELLED", "RATE_LIMIT", "RATE_LIMIT_DAILY", "RATE_LIMIT_INSTANT", "PARSE_ERROR",
            "CREDIT_EXHAUSTED", "LOCAL_CREDIT_EXHAUSTED", "UNSUPPORTED_QUERY", "DUPLICATE_IN_FLIGHT");

    private static final Set<String> BRAVE_OUTCOMES = Set.of("OK", "DISABLED", "COOLDOWN", "RATE_LIMIT_LOCAL",
            "HTTP_429", "HTTP_503", "HTTP_ERROR", "EXCEPTION", "UNKNOWN");
    private static final Set<String> MASKABLE_FAILURES = Set.of("AUTH_OR_CONFIG", "TIMEOUT_OR_BUDGET", "PROVIDER_ERROR",
            "RATE_LIMIT", "RATE_LIMIT_DAILY", "RATE_LIMIT_INSTANT", "PARSE_ERROR");
    private static final List<String> DYNAMIC_PREFETCH_COUNTS = List.of(
            "rag.dynamic.searchCalls", "rag.dynamic.dedupedCount");
    private static final Set<String> FRESHNESS_STATES = Set.of("NOT_APPLICABLE", "BASELINE_GROUNDED",
            "FRESH_VERIFIED", "CACHED_REUSED", "CONFLICT_DETECTED", "UNVERIFIED_RECENCY");
    private static final List<String> RECONCILIATION_COUNTS = List.of(
            "web.reconcile.sameUrlGroups", "web.reconcile.exactDedupedCount", "web.reconcile.paraphraseDedupedCount",
            "web.reconcile.updatedSlotCount", "web.reconcile.complementaryCount", "web.reconcile.conflictCount",
            "web.reconcile.olderRejectedCount", "web.reconcile.corroboratedCount", "web.reconcile.elapsedMs");
    private static final List<String> RECONCILIATION_CONTENT_KEYS = List.of(
            "web.legacy.adoptedContentKeys", "web.codex.adoptedContentKeys",
            "web.codex.corroboratedContentKeys", "web.reconcile.conflictContentKeys",
            "web.openai.adoptedContentKeys");
    private static final String DUPLICATE_SEARCH_SUPPRESSED = "rag.dynamic.duplicateSearchSuppressed";

    private static final Set<String> SUBSYSTEM_STATES = Set.of("VERIFIED_OK", "SKIPPED_BY_POLICY",
            "EXECUTED_NO_EVIDENCE", "EXECUTION_FAILED", "AUTH_OR_QUOTA_LIMITED",
            "RECOVERED_BY_FALLBACK", "PARTIAL_WITH_RESIDUAL_FAILURE", "BUDGET_EXHAUSTED", "PROVIDER_BUSY");

    record ControllerPrefetch(ChatRunExecutionContext run, String ownerHash, String requestHash,
                              String traceHash, Map<String, List<Map<String, Object>>> rows,
                              Map<String, Object> dynamicFacts, Map<String, Object> internalFacts) { }

    /** Called only at the controller's completed, freshly cleared prefetch boundary. */
    static void captureControllerPrefetch(ChatRequestDto req, long startedAtEpochMs, String retrievalExecutionId) {
        TraceStore.putInternal(PREFETCH, null);
        var run = ChatRunExecutionContext.current();
        long now = System.currentTimeMillis();
        if (req == null || run == null || !run.belongsToSession(req.getSessionId()) || !run.permitsEmission()
                || req.getVerifiedRequestOwnerHash() == null || !hashed(retrievalExecutionId) || startedAtEpochMs <= 0 || startedAtEpochMs > now) return;
        String requestHash = correlationHash(org.slf4j.MDC.get("x-request-id"));
        String traceHash = correlationHash(currentTraceId());
        if (requestHash == null || traceHash == null || !traceHash.equals(TraceStore.get("trace.id"))) return;
        var rows = new java.util.LinkedHashMap<String, List<Map<String, Object>>>();
        for (String provider : List.of("naver", "brave", "exa", "codex_auth", "openai")) {
            String key = switch (provider) {
                case "naver" -> "web.naver.filter.runs";
                case "brave" -> "web.brave.attempt.runs";
                case "exa" -> "web.exa.runs";
                case "openai" -> OPENAI_RESPONSES_RUNS;
                default -> "web.codex.runs";
            };
            if (!(TraceStore.get(key) instanceof List<?> source)) continue;
            var accepted = new java.util.ArrayList<Map<String, Object>>();
            for (Object item : source) {
                if (accepted.size() == 32) break;
                if (!(item instanceof Map<?, ?> row) || !provider.equals(row.get("provider"))
                        || !retrievalExecutionId.equals(row.get("retrievalExecutionId"))
                        || (hashed(row.get("requestId")) && !requestHash.equals(row.get("requestId")))
                        || !(row.get("startedAtEpochMs") instanceof Number start) || start.longValue() < startedAtEpochMs
                        || start.longValue() > now
                        || !hashed(row.get("searchExecutionId")) || !hashed(row.get("providerAttemptId"))) continue;
                if (!(row.get("finishedAtEpochMs") instanceof Number end)) {
                    var pending = pendingProviderWire(provider, requestHash, row);
                    if (!pending.isEmpty()) accepted.add(pending);
                    continue;
                }
                if (end.longValue() < start.longValue() || end.longValue() > now) continue;
                if ("codex_auth".equals(provider)) {
                    if (run.codexSearchAllowed() && accepted.isEmpty()) {
                        Map<String, Object> safe = nativeSearchRow(row, start.longValue(), end.longValue(), requestHash);
                        if (!safe.isEmpty()) accepted.add(safe);
                    }
                    continue;
                }
                if ("openai".equals(provider)) {
                    var safe = responsesSearchRow(row, start.longValue(), end.longValue(), requestHash);
                    if (!safe.isEmpty()) accepted.add(safe);
                    break;
                }
                boolean tried = Boolean.TRUE.equals(row.get("clientAttemptObserved"));
                boolean received = Boolean.TRUE.equals(row.get("providerReceiptObserved"));
                boolean cached = Boolean.TRUE.equals(row.get("cacheHit"));
                int status = row.get("httpStatus") instanceof Number code ? code.intValue() : 0;
                boolean observedHttp = tried && received && !cached && status >= 100 && status <= 599;
                boolean withoutReceipt = !received && status == 0 && !(cached && tried)
                        && (tried || cached || provider.equals("exa"));
                if (!observedHttp && !withoutReceipt) continue;
                var safe = new java.util.LinkedHashMap<String, Object>();
                safe.put("provider", provider);
                safe.put("clientAttemptObserved", tried); safe.put("providerReceiptObserved", received); safe.put("cacheHit", cached);
                if (observedHttp) safe.put("httpStatus", status);
                safe.put("startedAtEpochMs", start.longValue()); safe.put("finishedAtEpochMs", end.longValue());
                safe.put("requestId", hashed(row.get("requestId")) ? row.get("requestId") : requestHash);
                for (String id : List.of("searchExecutionId", "providerAttemptId", "retrievalExecutionId", "queryHash"))
                    if (hashed(row.get(id))) safe.put(id, row.get(id));
                Object failure = row.get("failureClass");
                safe.put("failureClass", failure instanceof String label && FAILURE_CLASSES.contains(label) ? label
                        : provider.equals("brave") && "OK".equals(row.get("outcome")) ? "OK" : "UNKNOWN");
                if (provider.equals("brave") && row.get("outcome") instanceof String outcome && BRAVE_OUTCOMES.contains(outcome))
                    safe.put("outcome", outcome);
                if (provider.equals("naver") && cached && !tried && !received
                        && ("CACHE_HIT".equals(row.get("outcome")) || "CACHE_SHARED_IN_FLIGHT".equals(row.get("outcome"))))
                    safe.put("outcome", row.get("outcome"));
                if (provider.equals("exa")) safe.put("outcome", safe.get("failureClass"));
                safe.put("latencyMs", end.longValue() - start.longValue());
                for (String measure : List.of("queryLen", "resultCount")) {
                    if (row.get(measure) instanceof Number n && n.longValue() >= 0 && n.longValue() <= 1_000_000)
                        safe.put(measure, n.intValue());
                }
                for (String count : COUNT_FIELDS) {
                    Object value = row.get(count);
                    if (value instanceof Number number && number.longValue() >= 0 && number.longValue() <= 1_000_000)
                        safe.put(count, number.intValue());
                    else if ("unknown".equals(value)) safe.put(count, "unknown");
                }
                if (row.get("recoveredAt") instanceof String time) {
                    try { safe.put("recoveredAt", java.time.Instant.parse(time).toString()); }
                    catch (RuntimeException invalidTime) { /* no unverified recovery timestamp */ System.getLogger(ChatWorkflowRequestTraceEnvelope.class.getName()).log(System.Logger.Level.DEBUG,"recoveredAt parse failed; timestamp omitted");}
                }
                accepted.add(Map.copyOf(safe));
            }
            if (!accepted.isEmpty()) rows.put(key, List.copyOf(accepted));
        }
        var waits = controllerPrefetchWaits(requestHash, retrievalExecutionId, startedAtEpochMs, now);
        if (!waits.isEmpty()) rows.put(WEB_AWAIT_EVENTS, waits);
        var naverRows = rows.get("web.naver.filter.runs");
        var braveRows = rows.getOrDefault("web.brave.attempt.runs", List.of());
        if (naverRows != null && TraceStore.get("web.naver.masked.runs") instanceof List<?> masks) {
            rows.put("web.naver.filter.runs", naverRows.stream().map(row -> {
                if (!MASKABLE_FAILURES.contains(row.get("failureClass"))) return row;
                boolean successfulBrave = braveRows.stream().anyMatch(brave ->
                        row.get("searchExecutionId").equals(brave.get("searchExecutionId"))
                        && "OK".equals(brave.get("outcome"))
                        && brave.get("httpStatus") instanceof Number status && status.intValue() >= 200 && status.intValue() < 300
                        && brave.get("afterFilterCount") instanceof Number count && count.intValue() > 0);
                if (!successfulBrave) return row;
                boolean sameMask = masks.stream().limit(32).anyMatch(item -> item instanceof Map<?, ?> mask
                        && row.get("providerAttemptId").equals(mask.get("providerAttemptId"))
                        && row.get("searchExecutionId").equals(mask.get("searchExecutionId"))
                        && "brave".equals(mask.get("maskedBy")));
                if (!sameMask) return row;
                var masked = new java.util.LinkedHashMap<>(row);
                masked.put("maskedBy", "brave");
                return Map.copyOf(masked);
            }).toList());
        }
        var dynamicFacts = new java.util.LinkedHashMap<String, Object>();
        for (String key : DYNAMIC_PREFETCH_COUNTS) {
            Object value = TraceStore.get(key);
            if ((value instanceof Integer || value instanceof Long) && value instanceof Number count
                    && count.longValue() >= 0 && count.longValue() <= 1_000_000_000L) {
                dynamicFacts.put(key, count.longValue());
            }
        }
        if (TraceStore.get(DUPLICATE_SEARCH_SUPPRESSED) instanceof Boolean suppressed) {
            dynamicFacts.put(DUPLICATE_SEARCH_SUPPRESSED, suppressed);
        }
        for (String key : List.of("chat.subsystem.legacyWebState", "chat.subsystem.codexWebState")) {
            if (TraceStore.get(key) instanceof String state && SUBSYSTEM_STATES.contains(state)) {
                dynamicFacts.put(key, state);
            }
        }
        if (TraceStore.get("web.codex.control") instanceof String ctrl
                && Set.of("auto", "live", "indexed", "off", "only").contains(ctrl)) {
            dynamicFacts.put("web.codex.control", ctrl);
        }
        if (TraceStore.get("web.codex.mode") instanceof String mode
                && Set.of("live", "cached", "indexed", "disabled", "off").contains(mode)) {
            dynamicFacts.put("web.codex.mode", mode);
        }
        for (String reasonKey : List.of("chat.subsystem.codexReason", "chat.subsystem.legacyReason")) {
            if (TraceStore.get(reasonKey) instanceof String reason && reason.matches("[A-Z0-9_]{2,40}")) {
                dynamicFacts.put(reasonKey, reason);
            }
        }
        if (TraceStore.get("chat.search.volatilityClass") instanceof String vc
                && Set.of("STABLE_KNOWLEDGE", "PERIODIC_UPDATE", "VOLATILE_FACT").contains(vc)) {
            dynamicFacts.put("chat.search.volatilityClass", vc);
        }
        for (String key : List.of("chat.search.freshnessState", "chat.search.freshnessStateBefore")) {
            if (TraceStore.get(key) instanceof String state && FRESHNESS_STATES.contains(state)) {
                dynamicFacts.put(key, state);
            }
        }
        for (String bKey : List.of("web.codex.enabled", "web.codex.invoked", "web.codex.searchCallObserved",
                "web.codex.rescuedLegacyFailure")) {
            if (TraceStore.get(bKey) instanceof Boolean b) dynamicFacts.put(bKey, b);
        }
        for (String nKey : List.of("web.codex.sourcesCount", "web.codex.afterFilterCount",
                "web.codex.contributedCount", "web.codex.latencyMs")) {
            if (TraceStore.get(nKey) instanceof Number n && n.longValue() >= 0 && n.longValue() <= 1_000_000L) {
                dynamicFacts.put(nKey, n.longValue());
            }
        }
        for (String key : RECONCILIATION_COUNTS) {
            Object value = TraceStore.get(key);
            if ((value instanceof Long || value instanceof Integer) && value instanceof Number count
                    && count.longValue() >= 0 && count.longValue() <= 1_000_000L) {
                dynamicFacts.put(key, count.longValue());
            }
        }
        var internalFacts = new java.util.LinkedHashMap<String, Object>();
        boolean openAiAdmitted = rows.containsKey(OPENAI_RESPONSES_RUNS);
        if (openAiAdmitted) internalFacts.put(OPENAI_ADMITTED, true);
        boolean openAiReturnedEvidence = rows.getOrDefault(OPENAI_RESPONSES_RUNS, List.of()).stream()
                .anyMatch(ChatWorkflowRequestTraceEnvelope::openAiSearchReturnedEvidence);
        if (openAiReturnedEvidence
                && TraceStore.get("web.openai.adoptedSnippetReferences") instanceof List<?> origins) {
            var references = origins.stream().filter(java.lang.ref.WeakReference.class::isInstance).limit(3).toList();
            if (!references.isEmpty()) internalFacts.put("web.openai.adoptedSnippetReferences", references);
        }
        for (String urlKey : List.of("web.legacy.sourceUrls", "web.codex.sourceUrls", "web.openai.sourceUrls")) {
            if ("web.openai.sourceUrls".equals(urlKey) && !openAiReturnedEvidence) continue;
            if (TraceStore.get(urlKey) instanceof Set<?> urls && !urls.isEmpty()) {
                var safeUrls = urls.stream().filter(String.class::isInstance).map(String.class::cast)
                        .limit(32).collect(java.util.stream.Collectors.toUnmodifiableSet());
                if (!safeUrls.isEmpty()) internalFacts.put(urlKey, safeUrls);
            }
        }
        for (String key : RECONCILIATION_CONTENT_KEYS) {
            if ("web.openai.adoptedContentKeys".equals(key) && !openAiReturnedEvidence) continue;
            if (TraceStore.get(key) instanceof Set<?> contentKeys) {
                var safeKeys = contentKeys.stream().filter(String.class::isInstance).map(String.class::cast)
                        .filter(value -> value.length() <= 320 || value.matches("url:.*#ver:[a-f0-9]{64}"))
                        .limit(32).collect(java.util.stream.Collectors.toUnmodifiableSet());
                internalFacts.put(key, safeKeys);
            }
        }
        if (!rows.isEmpty() || !dynamicFacts.isEmpty() || !internalFacts.isEmpty()) TraceStore.putInternal(PREFETCH,
                new ControllerPrefetch(run, req.getVerifiedRequestOwnerHash(), requestHash, traceHash,
                        Map.copyOf(rows), Map.copyOf(dynamicFacts), Map.copyOf(internalFacts)));
    }

    private static Map<String, Object> pendingProviderWire(String provider, String requestHash, Map<?, ?> row) {
        if (!requestHash.equals(row.get("requestId")) || !Boolean.TRUE.equals(row.get("clientAttemptObserved"))
                || !Boolean.FALSE.equals(row.get("providerReceiptObserved")) || Boolean.TRUE.equals(row.get("cacheHit"))
                || row.containsKey("finishedAtEpochMs")) return Map.of();
        boolean observedStart = switch (provider) {
            case "brave" -> "resttemplate_exchange".equals(row.get("clientAttemptBoundary"))
                    && "RESPONSE_NOT_OBSERVED".equals(row.get("failureClass")) && !row.containsKey("httpStatus");
            case "naver" -> "webclient_subscription".equals(row.get("clientAttemptBoundary"))
                    && "unknown".equals(row.get("failureClass")) && "unknown".equals(row.get("httpStatus"));
            default -> false;
        };
        if (!observedStart || COUNT_FIELDS.stream().anyMatch(key -> row.containsKey(key) && !"unknown".equals(row.get(key)))) {
            return Map.of();
        }
        var safe = new java.util.LinkedHashMap<String, Object>();
        for (String key : List.of("provider", "requestId", "retrievalExecutionId", "searchExecutionId", "providerAttemptId",
                "startedAtEpochMs", "clientAttemptBoundary", "clientAttemptObserved", "providerReceiptObserved")) {
            safe.put(key, row.get(key));
        }
        if (hashed(row.get("queryHash"))) safe.put("queryHash", row.get("queryHash"));
        safe.put("failureClass", "RESPONSE_NOT_OBSERVED");
        safe.put("outcome", "UNKNOWN");
        return Map.copyOf(safe);
    }

    static ControllerPrefetch takeControllerPrefetch(ChatRequestDto req) {
        Object value = TraceStore.get(PREFETCH);
        return value instanceof ControllerPrefetch prefetch && matches(req, prefetch) ? prefetch : null;
    }

    private static List<Map<String, Object>> controllerPrefetchWaits(String requestHash, String retrievalExecutionId,
            long startedAtEpochMs, long now) {
        if (!(TraceStore.get(WEB_AWAIT_EVENTS) instanceof List<?> source)) return List.of();
        var accepted = new java.util.ArrayList<Map<String, Object>>();
        for (Object item : source) {
            if (accepted.size() == 32) break;
            if (!(item instanceof Map<?, ?> row) || !"light".equals(row.get("stage"))
                    || !"public_light".equals(row.get("step")) || !requestHash.equals(row.get("requestId"))
                    || !retrievalExecutionId.equals(row.get("retrievalExecutionId"))
                    || !hashed(row.get("searchExecutionId")) || !hashed(row.get("providerAttemptId"))
                    || !(row.get("tsMs") instanceof Number time) || time.longValue() < startedAtEpochMs || time.longValue() > now
                    || !(row.get("engine") instanceof String engine) || !Set.of("naver", "brave", "exa").contains(engine)
                    || !(row.get("cause") instanceof String cause) || !Set.of("ok", "timeout", "budget_exhausted",
                            "cancelled", "interrupted", "execution", "done_null").contains(cause)
                    || !(row.get("timeoutMs") instanceof Number timeout) || timeout.longValue() < 0L || timeout.longValue() > 1_500L
                    || !(row.get("waitedMs") instanceof Number waited) || waited.longValue() < 0L || waited.longValue() > 1_000_000L) continue;
            accepted.add(Map.ofEntries(
                    Map.entry("stage", "light"), Map.entry("step", "public_light"), Map.entry("engine", engine),
                    Map.entry("cause", cause), Map.entry("requestId", requestHash), Map.entry("retrievalExecutionId", retrievalExecutionId),
                    Map.entry("searchExecutionId", row.get("searchExecutionId")), Map.entry("providerAttemptId", row.get("providerAttemptId")),
                    Map.entry("tsMs", time.longValue()), Map.entry("timeoutMs", timeout.longValue()), Map.entry("waitedMs", waited.longValue())));
        }
        return List.copyOf(accepted);
    }

    static Map<String, Object> nativeSearchRow(Map<?, ?> row, long start, long end) {
        return nativeSearchRow(row, start, end, null);
    }

    static Map<String, Object> nativeSearchRow(Map<?, ?> row, long start, long end, String fallbackRequestHash) {
        Object mode = row.get("nativeMode");
        Object outcome = row.get("outcome");
        if (!(mode instanceof String modeLabel) || !Set.of("cached", "indexed", "live").contains(modeLabel)
                || !(outcome instanceof String label) || !Set.of("ok", "no_search_event", "no_evidence",
                        "no_relevant_evidence", "partial_baseline_continued", "provider_error", "unexpected_tool",
                        "incomplete_turn", "truncated_events", "invalid_events", "auth_unavailable", "usage_limit",
                        "budget_exhausted", "timeout", "busy", "cancelled", "client_cancelled", "isolation_unavailable",
                        "auth_store_changed", "EXECUTION_FAILED", "VERIFIED_OK", "EXECUTED_NO_EVIDENCE",
                        "SKIPPED_BY_POLICY", "AUTH_OR_QUOTA_LIMITED", "BUDGET_EXHAUSTED", "PROVIDER_BUSY")
                        .contains(label)) return Map.of();
        if (!(row.get("requestCount") instanceof Number count) || count.longValue() < 0 || count.longValue() > 1_000
                || !(row.get("nativeSearchCompleted") instanceof Boolean completed)
                || completed != (count.longValue() > 0)) return Map.of();
        var safe = new java.util.LinkedHashMap<String, Object>();
        safe.put("provider", "codex_auth");
        safe.put("nativeMode", modeLabel);
        safe.put("outcome", label);
        safe.put("nativeSearchCompleted", completed);
        safe.put("requestCount", count.longValue());
        safe.put("requestCountScope", "native_web_search_completed_item");
        safe.put("latencyMs", end - start);
        if (hashed(row.get("requestId"))) safe.put("requestId", row.get("requestId"));
        else if (hashed(fallbackRequestHash)) safe.put("requestId", fallbackRequestHash);
        if (row.get("delegationReason") instanceof String reason
                && Set.of("missing_evidence", "freshness", "conflicting_evidence").contains(reason))
            safe.put("delegationReason", reason);
        for (String id : List.of("searchExecutionId", "providerAttemptId", "retrievalExecutionId", "queryHash",
                "researchTaskHash"))
            if (hashed(row.get(id))) safe.put(id, row.get(id));
        for (String key : List.of("queryLen", "resultCount", "afterFilterCount", "contributionCount",
                "nativeInputTokens", "nativeOutputTokens", "nativeCachedInputTokens")) {
            if (row.get(key) instanceof Number n && n.longValue() >= 0 && n.longValue() <= 1_000_000)
                safe.put(key, n.longValue());
        }
        return Map.copyOf(safe);
    }

    static boolean openAiSearchReturnedEvidence(Map<?, ?> row) {
        return "openai".equals(row.get("provider")) && "responses_web_search".equals(row.get("receiptKind"))
                && "OK".equals(row.get("outcome")) && Integer.valueOf(200).equals(row.get("httpStatus"))
                && Boolean.TRUE.equals(row.get("nativeSearchCompleted"))
                && row.get("resultCount") instanceof Number count && count.longValue() > 0;
    }

    private static Map<String, Object> responsesSearchRow(Map<?, ?> row, long start, long end, String requestHash) {
        if (!requestHash.equals(row.get("requestId")) || !"responses_web_search".equals(row.get("receiptKind"))
                || !"gpt-5.6-luna".equals(row.get("model")) || !Boolean.TRUE.equals(row.get("clientAttemptObserved"))
                || !(row.get("outcome") instanceof String outcome) || !Set.of("OK", "AUTH_OR_CONFIG", "RATE_LIMIT",
                        "PROVIDER_ERROR", "PARSE_ERROR", "CLIENT_CANCELLED", "TIMEOUT_OR_BUDGET",
                        "NO_COMPLETED_RESPONSE", "NO_CITATIONS", "NO_PROVIDER_CITATIONS",
                        "CITATION_NORMALIZATION_REJECTED", "CITATION_ORIGIN_UNCONFIRMED",
                        "CITATION_ORIGIN_ACCESS_BLOCKED", "CITATION_ORIGIN_BUDGET").contains(outcome)) return Map.of();
        boolean received = Boolean.TRUE.equals(row.get("providerReceiptObserved"));
        int status = row.get("httpStatus") instanceof Integer code ? code : 0;
        if (received && (status < 100 || status > 599) || !received && status != 0) return Map.of();
        var safe = new java.util.LinkedHashMap<String, Object>();
        for (String key : List.of("provider", "model", "receiptKind", "requestId", "retrievalExecutionId",
                "searchExecutionId", "providerAttemptId")) {
            safe.put(key, row.get(key));
        }
        safe.put("outcome", outcome);
        safe.put("requestCount", 1);
        safe.put("requestCountScope", "client_attempt");
        safe.put("clientAttemptObserved", true);
        safe.put("providerReceiptObserved", received);
        if (received) safe.put("httpStatus", status);
        if (received) {
            for (String key : List.of("providerRequestIdHash", "providerResponseIdHash")) {
                if (row.get(key) instanceof String hash && hash.matches("hash:[a-f0-9]{12}")) safe.put(key, hash);
            }
            if (row.get("nativeModel") instanceof String model
                    && model.matches("gpt-5\\.6-luna(?:-\\d{4}-\\d{2}-\\d{2})?")) safe.put("nativeModel", model);
        }
        if (row.get("failureReason") instanceof String reason && Set.of("ANNOTATION_OFFSET_INVALID",
                "ANNOTATION_URL_REJECTED", "INLINE_LINK_URL_REJECTED", "INLINE_LINK_DIFFERENT_DOCUMENT",
                "EXCERPT_UNUSABLE").contains(reason)) safe.put("failureReason", reason);
        safe.put("startedAtEpochMs", start);
        safe.put("finishedAtEpochMs", end);
        safe.put("latencyMs", end - start);
        if (row.get("nativeSearchCompleted") instanceof Boolean completed) safe.put("nativeSearchCompleted", completed);
        for (String key : List.of("nativeSearchCalls", "nativeSearchRequests", "resultCount", "returnedCount", "rawSize", "parsedCount",
                "afterFilterCount", "nativeInputTokens", "nativeOutputTokens", "nativeCachedInputTokens",
                "citationInvalidOffsetCount", "citationInvalidUrlCount", "citationMissingExcerptCount")) {
            if (row.get(key) instanceof Integer count && count >= 0 && count <= 1_000_000) safe.put(key, count);
        }
        return Map.copyOf(safe);
    }

    static void restoreControllerPrefetch(ChatRequestDto req, ControllerPrefetch prefetch) {
        if (prefetch == null || !matches(req, prefetch) || !prefetch.traceHash().equals(TraceStore.get("trace.id"))) return;
        prefetch.rows().forEach((key, incoming) -> {
            List<?> existing = TraceStore.get(key) instanceof List<?> rows ? rows : List.of();
            TraceStore.put(key, mergeRequestAttempts(prefetch.requestHash(), existing, incoming));
        });
        prefetch.dynamicFacts().forEach(TraceStore::put);
        prefetch.internalFacts().forEach(TraceStore::putInternal);
    }

    private static List<Map<?, ?>> mergeRequestAttempts(String requestHash, List<?> existing, List<?> incoming) {
        var merged = new ArrayList<Map<?, ?>>();
        var seenAttempts = new HashSet<AttemptIdentity>();
        for (List<?> batch : List.of(existing, incoming)) {
            for (Object item : batch) {
                if (!(item instanceof Map<?, ?> row) || !requestHash.equals(row.get("requestId"))) continue;
                Object attemptId = row.get("providerAttemptId");
                var identity = new AttemptIdentity(row.get("retrievalExecutionId"), row.get("searchExecutionId"), attemptId);
                if (attemptId == null || seenAttempts.add(identity)) merged.add(row);
            }
        }
        return List.copyOf(merged);
    }

    private record AttemptIdentity(Object retrievalId, Object searchId, Object attemptId) { }

    private static boolean matches(ChatRequestDto req, ControllerPrefetch prefetch) {
        var run = ChatRunExecutionContext.current();
        return req != null && run != null && run.sameRun(prefetch.run()) && run.belongsToSession(req.getSessionId())
                && run.permitsEmission() && prefetch.ownerHash().equals(req.getVerifiedRequestOwnerHash())
                && prefetch.requestHash().equals(correlationHash(org.slf4j.MDC.get("x-request-id")))
                && prefetch.traceHash().equals(correlationHash(currentTraceId()));
    }

    private static boolean hashed(Object value) { return value instanceof String id && id.matches("hash:[a-f0-9]{12}"); }
    private static String correlationHash(String id) { return id == null || id.isBlank() ? null : SafeRedactor.hashValueOrPreserve(id); }
    private static String currentTraceId() {
        for (String name : List.of("traceId", "trace", "x-request-id")) {
            String id = org.slf4j.MDC.get(name);
            if (id != null && !id.isBlank()) return id;
        }
        return null;
    }

    private ChatWorkflowRequestTraceEnvelope() {
    }

    static void rehydrateRequestCorrelation(String rawCorrelationId) {
        if (rawCorrelationId == null || rawCorrelationId.isBlank()) {
            return;
        }
        String correlationHash = SafeRedactor.hashValue(rawCorrelationId);
        if (correlationHash == null || correlationHash.isBlank()) {
            return;
        }
        TraceStore.put("trace.id", correlationHash);
        TraceStore.put("x-request-id", correlationHash);
        TraceStore.put("requestId", correlationHash);
        TraceStore.put("traceId", correlationHash);
    }

    static void seed(ChatRequestDto req, String sessionKey) {
        try {
            TraceStore.put("trace.runId", String.format(
                    "chat:%s:%d", SafeRedactor.hashValue(sessionKey), System.nanoTime()));

            String requestSid = null;
            try {
                requestSid = org.slf4j.MDC.get("sid");
                if (requestSid != null && !requestSid.isBlank()
                        && sessionKey != null && !requestSid.equals(sessionKey)) {
                    TraceStore.putIfAbsent("req.sid", SafeRedactor.hashValue(requestSid));
                    if (org.slf4j.MDC.get("requestSid") == null) {
                        org.slf4j.MDC.put("requestSid", requestSid);
                    }
                }
            } catch (Throwable failure) {
                ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.requestSid", failure);
            }

            try {
                if (req.getSessionId() != null) {
                    TraceStore.put("chatSessionHash",
                            SafeRedactor.hashValue(String.valueOf(req.getSessionId())));
                    if (org.slf4j.MDC.get("chatSessionId") == null) {
                        org.slf4j.MDC.put("chatSessionId", String.valueOf(req.getSessionId()));
                    }
                }
            } catch (Throwable failure) {
                ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.chatSessionId", failure);
            }

            String traceId = null;
            try {
                traceId = org.slf4j.MDC.get("traceId");
                if (traceId == null || traceId.isBlank()) {
                    traceId = org.slf4j.MDC.get("trace");
                }
                if (traceId == null || traceId.isBlank()) {
                    traceId = org.slf4j.MDC.get("x-request-id");
                }
            } catch (Throwable failure) {
                ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.mdcTraceId", failure);
            }
            if (traceId == null || traceId.isBlank()) {
                traceId = java.util.UUID.randomUUID().toString();
            }
            rehydrateRequestCorrelation(traceId);

            if (sessionKey != null && !sessionKey.isBlank()) {
                TraceStore.put("sid", SafeRedactor.hashValue(sessionKey));
                try {
                    org.slf4j.MDC.put("sid", sessionKey);
                    org.slf4j.MDC.put("sessionId", sessionKey);
                } catch (Throwable failure) {
                    ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.mdcSession", failure);
                }
            }

            try {
                java.util.Map<String, Object> breadcrumb = new java.util.LinkedHashMap<>();
                breadcrumb.put("conversationSidHash", SafeRedactor.hashValue(sessionKey));
                breadcrumb.put("requestSidHash", SafeRedactor.hashValue(requestSid));
                breadcrumb.put("chatSessionHash",
                        SafeRedactor.hashValue(String.valueOf(req.getSessionId())));
                breadcrumb.put("traceIdHash", SafeRedactor.hashValue(traceId));
                ai.abandonware.nova.orch.trace.OrchEventEmitter.breadcrumb(
                        "conversation.breadcrumb.seed",
                        "Seeded conversation breadcrumb in MDC/TraceStore",
                        "ChatWorkflow.continueChat",
                        breadcrumb);
            } catch (Throwable failure) {
                ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.breadcrumb", failure);
            }
        } catch (Exception failure) {
            ChatWorkflowTraceSuppressions.traceSuppressed("traceSeed.envelope", failure);
        }
    }
}
