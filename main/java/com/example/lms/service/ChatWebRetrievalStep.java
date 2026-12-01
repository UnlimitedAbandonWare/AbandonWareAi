package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.search.TraceStore;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.util.HashUtil;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HtmlTextUtil;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.function.BooleanSupplier;
import java.util.regex.Pattern;

/** Executes the initial retrieval for a chat request whose web route is enabled. */
final class ChatWebRetrievalStep {
    private static final Pattern QUERY_WHITESPACE = Pattern.compile("(?U)\\s+");
    private ChatWebRetrievalStep() {}

    record Request(String query, List<String> planned, int limit, Long sessionId,
                   Map<String, Object> metadata, OrchestrationHints hints,
                   boolean lowBudget, List<Content> approvedEvidence, boolean useWebOnly, boolean lightMode) {}

    interface HybridLookup {
        List<Content> retrieve(List<String> queries, int limit, Long sessionId, Map<String, Object> metadata);
    }

    static List<Content> run(Request request, HybridLookup hybrid, ContentRetriever analyzeWebSearchRetriever,
                             ContentRetriever webSearchRetriever, BooleanSupplier optionalFallback) {
        long webStartedNs = System.nanoTime();
        try {
            List<Content> fused = retrievePrimary(request, hybrid, analyzeWebSearchRetriever, webSearchRetriever);
            return applyFallback(request, fused, analyzeWebSearchRetriever, webSearchRetriever, optionalFallback);
        } finally {
            long elapsedMs = Math.max(0L, (System.nanoTime() - webStartedNs) / 1_000_000L);
            TraceStore.put("rag.pipeline.preparation.web_search.latencyMs", elapsedMs);
        }
    }

    private static List<Content> retrievePrimary(Request request, HybridLookup hybrid,
                                                ContentRetriever analyzeWebSearchRetriever,
                                                ContentRetriever webSearchRetriever) {
        String finalQuery = request.query();
        int plateLimit = request.limit();
        Long sessionIdLong = request.sessionId();
        Map<String, Object> metaHints = request.metadata();
        OrchestrationHints hints = request.hints();
        boolean preLlmRetrievalBudgetLow = request.lowBudget();
        List<Content> approvedToolWebEvidence = request.approvedEvidence();
        boolean forceLightSearchMode = request.lightMode();
        var route = metaHints == null ? null : metaHints.get("rag.dynamic.route");
        boolean hasPlan = request.planned() != null && !request.planned().isEmpty();
        List<String> queries = hasPlan ? uniqueQueries(request.planned()) : List.of(finalQuery);
        String primaryQuery = queries.isEmpty() ? finalQuery : queries.get(0);
        // The supplier validated provider identity and request scope before returning these snippets.
        int prefetchLimit = Math.min(plateLimit, forceLightSearchMode ? 8 : 12);
        List<Content> prefetched = matchingPrefetchedWebContents(metaHints, primaryQuery, prefetchLimit);
        if (prefetched.isEmpty() && finalQuery != null && !finalQuery.isBlank()
                && !logicalQuery(finalQuery).equals(logicalQuery(primaryQuery))) {
            prefetched = matchingPrefetchedWebContents(metaHints, finalQuery, prefetchLimit);
        }
        // Legacy in-process FORCE_LIGHT callers can supply snippets without identity metadata.
        // A partially supplied or mismatched identity never enters this compatibility path.
        if (prefetched.isEmpty() && forceLightSearchMode && route == null && metaHints != null
                && !metaHints.containsKey("prefetch.web.query") && !metaHints.containsKey("prefetch.web.queryHash")
                && !metaHints.containsKey("web.chatWorkflowPreparedQueryHash")) {
            prefetched = prefetchedWebContents(metaHints, prefetchLimit, true);
        }
        if (approvedToolWebEvidence == null && !prefetched.isEmpty()
                && (forceLightSearchMode || route == DynamicRagRoute.LITE_RAG
                    || (route == DynamicRagRoute.WEB_SEARCH_RAG
                        && (queries.size() == 1 || prefetched.size() >= 3)))) {
            TraceStore.put("retrieval.web.matchedPrefetch.used", true);
            TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
            TraceStore.inc("rag.dynamic.dedupedCount");
            if (forceLightSearchMode) {
                TraceStore.put("search.mode.lightPrefetch.hybridBypass", true);
                TraceStore.put("search.mode.lightPrefetch.hybridBypass.count", prefetched.size());
                TraceStore.put("search.mode.lightPrefetch.hybridBypass.reason", "prefetched_web_evidence");
            }
            return prefetched;
        }
        List<Content> fused;
        if (preLlmRetrievalBudgetLow) {
            fused = List.of();
            try {
                TraceStore.put("retrieval.preLlm.heavyRetrieval.skipped", true);
                TraceStore.put("retrieval.preLlm.heavyRetrieval.skipReason", "request_budget_low");
            } catch (Exception ignore) { ChatWorkflowTraceSuppressions.traceSuppressed("retrieval.preLlmHeavySkipTrace", ignore); }
        } else if (approvedToolWebEvidence != null) {
            // This request's approved supplier owns web search, including empty results.
            // Vector documents retain their separate existing retrieval path below.
            fused = approvedToolWebEvidence;
        } else if (request.useWebOnly()) {
            // Web-only retrieval (still plate-scoped via metadata hints)
            boolean webHardDownNow = false;
            try {
                long skipped = TraceStore.getLong("web.await.skipped.count");
                webHardDownNow = (hints != null && hints.isWebRateLimited())
                        || Boolean.TRUE.equals(TraceStore.get("web.hardDown"))
                        || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited.effective"))
                        || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited"))
                        || skipped >= 2;
            } catch (Exception ignore) {
                ChatWorkflowTraceSuppressions.traceSuppressed("webHardDown.nowCheck", ignore); webHardDownNow = (hints != null && hints.isWebRateLimited());
            }

            List<Content> tmp = new java.util.ArrayList<>();
            if (hints != null && hints.isAllowWeb() && !webHardDownNow) {
                boolean steerWebRoute = route == DynamicRagRoute.WEB_SEARCH_RAG;
                int maxQueries = steerWebRoute ? DynamicRagRoute.WEB_SEARCH_RAG.maxQueries() : 1;
                for (String branch : queries.stream().limit(maxQueries).toList()) {
                    if (!prefetched.isEmpty() && (logicalQuery(branch).equals(logicalQuery(primaryQuery))
                            || (finalQuery != null && logicalQuery(branch).equals(logicalQuery(finalQuery))))) {
                        TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
                        TraceStore.inc("rag.dynamic.dedupedCount");
                        continue;
                    }
                    if (com.example.lms.service.guard.PIISanitizer.containsPrivateData(branch)) continue;
                    if (Boolean.TRUE.equals(TraceStore.get("web.hardDown"))) break;
                    var qObj = QueryUtils.buildQuery(branch, sessionIdLong, null, metaHints);
                    var results = searchWeb(qObj, route != DynamicRagRoute.LITE_RAG && shouldUseAnalyzeWeb(metaHints),
                            analyzeWebSearchRetriever, webSearchRetriever);
                    if (results != null) tmp.addAll(results);
                }
            } else {
                try {
                    TraceStore.put("retrieval.web.skipped", true);
                    TraceStore.put("retrieval.web.skipped.reason",
                            webHardDownNow ? "webHardDown" : "allowWeb=false");
                } catch (Exception ignore) { ChatWorkflowTraceSuppressions.traceSuppressed("retrieval.webSkippedTrace", ignore); }
            }
            fused = tmp;
        } else {
            TraceStore.inc("rag.dynamic.searchCalls");
            fused = hybrid.retrieve(hasPlan ? queries : request.planned(), plateLimit, sessionIdLong, metaHints);
        }
        if (approvedToolWebEvidence != null || prefetched.isEmpty()) return fused;
        TraceStore.put("retrieval.web.matchedPrefetch.used", true);
        if (fused == null || fused.isEmpty()) return prefetched;
        // Bound the combined pool while keeping a matched source available to the reranker.
        return java.util.stream.Stream.concat(prefetched.stream(), fused.stream())
                .distinct().limit(plateLimit).toList();
    }

    private static List<Content> searchWeb(dev.langchain4j.rag.query.Query query, boolean allowAnalyze,
            ContentRetriever analyze, ContentRetriever standard) {
        if (allowAnalyze && analyze != null) {
            try {
                TraceStore.inc("rag.dynamic.searchCalls");
                List<Content> analyzed = analyze.retrieve(query);
                if (analyzed != null && !analyzed.isEmpty()) return analyzed;
            } catch (java.util.concurrent.CancellationException cancelled) {
                throw cancelled;
            } catch (RuntimeException failure) {
                ChatWorkflowTraceSuppressions.traceSuppressed("retrieval.analyzeWeb", failure);
            }
        }
        TraceStore.inc("rag.dynamic.searchCalls");
        return standard.retrieve(query);
    }

    private static List<Content> applyFallback(Request request, List<Content> fused,
                                               ContentRetriever analyzeWebSearchRetriever,
                                               ContentRetriever webSearchRetriever, BooleanSupplier optionalFallback) {
        String finalQuery = request.query();
        Long sessionIdLong = request.sessionId();
        Map<String, Object> metaHints = request.metadata();
        OrchestrationHints hints = request.hints();
        boolean preLlmRetrievalBudgetLow = request.lowBudget();
        List<Content> approvedToolWebEvidence = request.approvedEvidence();
        boolean webHardDownNow = false;
        try {
            long skipped = TraceStore.getLong("web.await.skipped.count");
            webHardDownNow = (hints != null && hints.isWebRateLimited())
                    || Boolean.TRUE.equals(TraceStore.get("web.hardDown"))
                    || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited.effective"))
                    || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited"))
                    || skipped >= 2;
        } catch (Exception ignore) {
            ChatWorkflowTraceSuppressions.traceSuppressed("webHardDown.fallbackCheck", ignore); webHardDownNow = (hints != null && hints.isWebRateLimited());
        }

        if (approvedToolWebEvidence == null
                && !request.useWebOnly()
                && !preLlmRetrievalBudgetLow && (fused == null || fused.isEmpty()) && hints != null && hints.isAllowWeb()
                && !webHardDownNow && optionalFallback.getAsBoolean()) {
            try {
                TraceStore.put("fallback.webOnly", true);
                var qObj = QueryUtils.buildQuery(finalQuery, sessionIdLong, null, metaHints);
                List<Content> webOnly = null;
                if (shouldUseAnalyzeWeb(metaHints) && analyzeWebSearchRetriever != null) {
                    try {
                        TraceStore.inc("rag.dynamic.searchCalls");
                        webOnly = analyzeWebSearchRetriever.retrieve(qObj);
                    } catch (Exception e) {
                        TraceStore.put("fallback.webOnly.analyzeError", SafeRedactor.traceLabelOrFallback(e.getMessage(), ""));
                    }
                }
                if (webOnly == null || webOnly.isEmpty()) {
                    TraceStore.inc("rag.dynamic.searchCalls");
                    webOnly = webSearchRetriever.retrieve(qObj);
                }
                if (webOnly != null && !webOnly.isEmpty()) {
                    fused = webOnly;
                    TraceStore.put("fallback.webOnly.count", webOnly.size());
                }
            } catch (Exception e) {
                TraceStore.put("fallback.webOnly.error", SafeRedactor.traceLabelOrFallback(e.getMessage(), ""));
            }
        } else if ((fused == null || fused.isEmpty()) && webHardDownNow) {
            try {
                TraceStore.put("fallback.webOnly.skipped", true);
                TraceStore.put("fallback.webOnly.skipped.reason", "webHardDown");
            } catch (Exception ignore) { ChatWorkflowTraceSuppressions.traceSuppressed("fallback.webOnlySkippedTrace", ignore); }
        }
        return fused;
    }

    private static List<String> uniqueQueries(List<String> planned) {
        Map<String, String> queries = new LinkedHashMap<>();
        for (String query : planned) {
            if (query == null) continue;
            if (queries.putIfAbsent(logicalQuery(query), query) != null) {
                TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
                TraceStore.inc("rag.dynamic.dedupedCount");
            }
        }
        return List.copyOf(queries.values());
    }

    private static String logicalQuery(String query) {
        // Keep site, date, version and other operators in the identity.
        return QUERY_WHITESPACE.matcher(query).replaceAll(" ").trim().toLowerCase(Locale.ROOT);
    }

    static List<Content> matchingPrefetchedWebContents(Map<String, Object> metaHints, String query, int limit) {
        if (metaHints == null || query == null || query.isBlank() || limit <= 0
                || !(metaHints.get("prefetch.web.query") instanceof String prepared)
                || !logicalQuery(query).equals(logicalQuery(prepared))
                || (!HashUtil.sha256(prepared.trim()).equals(metaHints.get("web.chatWorkflowPreparedQueryHash"))
                    && !HashUtil.sha256(query.trim()).equals(metaHints.get("web.chatWorkflowPreparedQueryHash")))
                || !prefetchScopeMatches(metaHints, "providerScope", "webProviders")
                || !prefetchScopeMatches(metaHints, "searchMode", "searchMode")
                || !prefetchScopeMatches(metaHints, "filterScope", "webFilterScope")
                || !prefetchScopeMatches(metaHints, "freshness", "webFreshness")) {
            return java.util.List.of();
        }
        return prefetchedWebContents(metaHints, limit, false);
    }

    private static boolean prefetchScopeMatches(Map<String, Object> metadata, String prefetchKey, String currentKey) {
        Object prefetched = metadata.get("prefetch.web." + prefetchKey);
        return prefetched == null || Objects.equals(prefetched, metadata.get(currentKey));
    }

    private static List<Content> prefetchedWebContents(Map<String, Object> metaHints, int limit, boolean legacy) {
        if (limit <= 0) return List.of();
        Object raw = metaHints.get("prefetch.web.snippets");
        if (!(raw instanceof java.util.List<?> values) || values.isEmpty()) {
            return java.util.List.of();
        }
        java.util.List<Content> out = new java.util.ArrayList<>();
        for (Object value : values) {
            Content converted = prefetchedWebContent(value, legacy);
            if (converted != null) {
                out.add(converted);
            }
            if (out.size() >= limit) {
                break;
            }
        }
        return java.util.List.copyOf(out);
    }

    private static Content prefetchedWebContent(Object value, boolean legacy) {
        if (value == null) {
            return null;
        }
        String snippet;
        java.util.Map<String, Object> metadata = new java.util.LinkedHashMap<>();
        if (value instanceof Content content) {
            snippet = contentText(content);
            if (content.textSegment() != null && content.textSegment().metadata() != null) {
                metadata.putAll(content.textSegment().metadata().toMap());
            }
        } else if (value instanceof dev.langchain4j.data.segment.TextSegment segment) {
            snippet = segment.text();
            if (segment.metadata() != null) {
                metadata.putAll(segment.metadata().toMap());
            }
        } else if (value instanceof java.util.Map<?,?> structured) {
            snippet = structuredSnippetText(structured);
            copyStructuredPrefetchMetadata(metadata, structured);
        } else {
            snippet = String.valueOf(value);
        }
        if (snippet == null || snippet.isBlank()) {
            return null;
        }
        snippet = snippet.trim();

        String sourceUrl = declaredPrefetchUrl(metadata);
        if (sourceUrl == null) {
            sourceUrl = prefetchedWebSourceUrl(snippet);
        }
        if (sourceUrl == null && legacy) {
            sourceUrl = RagEvidenceAttributionService.firstUrlFromText(snippet);
        }
        sourceUrl = HtmlTextUtil.normalizeUrl(sourceUrl);
        if (!isWebUrl(sourceUrl)) {
            return null;
        }
        metadata.put("url", sourceUrl);
        metadata.putIfAbsent("source", sourceUrl);
        metadata.putIfAbsent("retrieval_lane", "prefetch.web");
        metadata.putIfAbsent("prefetch.web.source", "controller_prefetch");
        return Content.from(dev.langchain4j.data.segment.TextSegment.from(
                snippet, dev.langchain4j.data.document.Metadata.from(metadata)));
    }

    private static String contentText(Content content) {
        return content == null || content.textSegment() == null ? null : content.textSegment().text();
    }

    private static String structuredSnippetText(java.util.Map<?,?> structured) {
        for (String key : List.of("snippet", "text", "body", "content", "passage", "summary", "description", "excerpt")) {
            Object value = structured.get(key);
            if (value != null && !String.valueOf(value).isBlank()) {
                return String.valueOf(value);
            }
        }
        return null;
    }

    private static void copyStructuredPrefetchMetadata(
            java.util.Map<String, Object> target,
            java.util.Map<?,?> structured) {
        java.util.Set<String> bodyKeys = java.util.Set.of(
                "snippet", "text", "body", "content", "passage", "summary", "description", "excerpt");
        for (java.util.Map.Entry<?,?> entry : structured.entrySet()) {
            if (entry.getKey() == null || entry.getValue() == null) {
                continue;
            }
            String key = String.valueOf(entry.getKey()).trim();
            if (key.isBlank() || bodyKeys.contains(key.toLowerCase(java.util.Locale.ROOT))) {
                continue;
            }
            Object value = entry.getValue();
            if (value instanceof String || value instanceof Number || value instanceof Boolean
                    || value instanceof Character || value instanceof java.util.UUID || value instanceof Enum<?>) {
                target.put(key, value);
            }
        }
    }

    private static String declaredPrefetchUrl(java.util.Map<String, Object> metadata) {
        for (String key : List.of("url", "sourceUrl", "source_url", "link", "href", "canonical",
                "permalink", "document_url", "uri", "source")) {
            Object value = metadata.get(key);
            if (value == null) {
                continue;
            }
            String candidate = HtmlTextUtil.normalizeUrl(String.valueOf(value));
            if (isWebUrl(candidate)) {
                return candidate;
            }
        }
        return null;
    }

    private static boolean isWebUrl(String value) {
        return value != null
                && (value.regionMatches(true, 0, "https://", 0, 8)
                || value.regionMatches(true, 0, "http://", 0, 7));
    }

    private static String prefetchedWebSourceUrl(String snippet) {
        if (snippet == null || snippet.isBlank()) {
            return null;
        }
        try {
            String declaredSource = HtmlTextUtil.extractSearchSourceUrl(snippet);
            if (declaredSource != null) {
                return declaredSource;
            }
            String href = HtmlTextUtil.extractFirstHref(snippet);
            if (href != null && !href.isBlank()) {
                return HtmlTextUtil.normalizeUrl(href);
            }
        } catch (Exception ignore) {
            ChatWorkflowTraceSuppressions.traceSuppressed("prefetch.web.hrefUrl", ignore);
        }
        return null;
    }

    private static boolean shouldUseAnalyzeWeb(Map<String, Object> metaHints) {
        if (metaHints == null) {
            return false;
        }
        try {
            Object sm = metaHints.get("searchMode");
            String mode = (sm == null ? "" : sm.toString());
            if ("OFF".equalsIgnoreCase(mode)) {
                return false;
            }
            if ("FORCE_LIGHT".equalsIgnoreCase(mode)) {
                return false;
            }
            if ("FORCE_DEEP".equalsIgnoreCase(mode)) {
                return true;
            }

            Object ea = metaHints.get("enableAnalyze");
            if (ea == null) {
                // AUTO + no flag -> default to false (stay cheap)
                return false;
            }
            if (ea instanceof Boolean b) {
                return b;
            }
            String s = ea.toString();
            return "true".equalsIgnoreCase(s) || "1".equals(s) || "yes".equalsIgnoreCase(s);
        } catch (Exception ignore) {
            ChatWorkflowTraceSuppressions.traceSuppressed("selfask.planBool", ignore); return false;
        }
    }
}
