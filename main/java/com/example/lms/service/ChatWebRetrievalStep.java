package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.extract.RequestedSourceUrl;
import com.example.lms.service.rag.detector.QueryRiskClassifier;
import com.example.lms.service.rag.detector.RiskBand;
import com.example.lms.search.SearchQueryConstraints;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.guard.PIISanitizer;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.gptsearch.decision.ConstraintRoutingResolver;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.util.HashUtil;
import com.example.lms.util.QueryTypeHeuristics.ScopedEntity;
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
    private static final List<String> STRUCTURED_TEXT_KEYS = List.of(
            "snippet", "text", "body", "content", "passage", "summary", "description", "excerpt");
    private static final List<String> STRUCTURED_CONTAINER_KEYS = List.of(
            "textsegment", "segment", "content", "passage", "document", "result", "item");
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
            var guard = GuardContextHolder.get();
            String original = guard == null || guard.getUserQuery() == null || guard.getUserQuery().isBlank()
                    ? request.query() : guard.getUserQuery();
            if (ConstraintRoutingResolver.hasExplicitWebSearchProhibition(original)
                    || (request.metadata() != null && "OFF".equalsIgnoreCase(
                            Objects.toString(request.metadata().get("searchMode"), "")))) return List.of();
            var source = RequestedSourceUrl.fromQuery(original);
            if (request.approvedEvidence() == null && request.hints() != null && request.hints().isAllowWeb()
                    && !request.lowBudget() && !request.hints().isStrikeMode() && !request.hints().isBypassMode()
                    && webSearchRetriever instanceof WebSearchRetriever standard) {
                if (source != null) {
                    var document = standard.fetchUserSelectedDocument(source, documentBudget(request), request.metadata(), original);
                    if (document != null) return List.of(document);
                    Object outcome = TraceStore.get("web.origin.fetchOutcome");
                    if (List.of("NOT_FOUND", "AUTH_OR_ACCESS", "RATE_LIMIT", "POLICY_BLOCKED").contains(
                            Objects.toString(outcome, ""))) return List.of();
                } else if (!request.hints().isWebRateLimited() && !WebSearchRetriever.hasTerminalProviderReceipt()
                        && !original.contains("://") && QueryRiskClassifier.classify(original, null) != RiskBand.HIGH) {
                    // A single versioned API type resolves to a publisher URL without a search-engine guess.
                    var api = com.example.lms.util.QueryTypeHeuristics.javaOfficialSource(original);
                    if (api != null && !api.sections() && api.path().contains("/docs/api/")) {
                        var uri = java.net.URI.create("https://" + api.host() + api.path());
                        var document = standard.fetchUserSelectedDocument(uri, documentBudget(request), request.metadata(), original);
                        if (document != null) return List.of(document);
                        if (WebSearchRetriever.hasTerminalProviderReceipt() || List.of("AUTH_OR_ACCESS", "RATE_LIMIT",
                                "POLICY_BLOCKED").contains(Objects.toString(TraceStore.get("web.origin.fetchOutcome"), ""))) {
                            return List.of();
                        }
                    }
                }
                if (source == null && !request.hints().isWebRateLimited() && !WebSearchRetriever.hasTerminalProviderReceipt()
                        && WebSearchRetriever.requestsOfficialDocument(original)) {
                    var document = standard.fetchRequestedOfficialDocument(original, documentBudget(request), request.metadata());
                    if (document != null) return List.of(document);
                }
            }
            PrimaryResult primary = retrievePrimary(request, hybrid, analyzeWebSearchRetriever,
                    webSearchRetriever, optionalFallback);
            var results = applyFallback(request, primary.contents(), analyzeWebSearchRetriever, webSearchRetriever, optionalFallback);
            if (source == null) {
                // A web-only prefetch replaces the index search, but may still need the publisher's own text.
                if ((primary.reusedLitePrefetch() && !request.useWebOnly()) || request.approvedEvidence() != null
                        || request.hints() == null || !request.hints().isAllowWeb()
                        || request.hints().isWebRateLimited() || WebSearchRetriever.hasTerminalProviderReceipt()
                        || request.lowBudget() || request.hints().isStrikeMode() || request.hints().isBypassMode()
                        || QueryRiskClassifier.classify(original, null) == RiskBand.HIGH
                        || !(webSearchRetriever instanceof WebSearchRetriever standard)) return results;
                List<Content> hydrated = standard.hydratePublisherPassage(
                        original, results, documentBudget(request), request.metadata());
                return hydrated == null || hydrated.isEmpty() ? results : hydrated;
            }
            // Index snippets can diagnose availability, but cannot establish what the requested page contains.
            return results.stream().filter(result -> "official_document".equals(
                    result.textSegment().metadata().getString("provider"))
                    && source.toString().equals(RagEvidenceAttributionService.publicContentSourceUrl(result))).toList();
        } finally {
            long elapsedMs = Math.max(0L, (System.nanoTime() - webStartedNs) / 1_000_000L);
            TraceStore.put("rag.pipeline.preparation.web_search.latencyMs", elapsedMs);
        }
    }

    private static long documentBudget(Request request) {
        var metadata = request.metadata() == null ? Map.<String, Object>of() : request.metadata();
        Object mode = metadata.get("searchMode");
        if ((ChatRunExecutionContext.current() != null || TimeBudgetContext.get() != null)
                && (mode == null || "AUTO".equalsIgnoreCase(mode.toString()))) {
            // Apply the exact-document limit and answer reserve against the active request and stage deadlines.
            Object planBudget = metadata.get("plan.webBudgetMs");
            long limit = planBudget instanceof Number value ? value.longValue() : Long.MAX_VALUE;
            return Math.min(limit, TimeBudgetContext.capOptionalWaitMillis(2_500L, 4_000L));
        }
        Object budget = metadata.get("webBudgetMs");
        return budget instanceof Number value && value.longValue() > 0L ? value.longValue() : Long.MAX_VALUE;
    }

    private record PrimaryResult(List<Content> contents, boolean reusedLitePrefetch) {}

    private static PrimaryResult retrievePrimary(Request request, HybridLookup hybrid,
                                                ContentRetriever analyzeWebSearchRetriever,
                                                ContentRetriever webSearchRetriever,
                                                BooleanSupplier optionalFallback) {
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
        List<Content> prefetched = List.of();
        String prefetchQuery = primaryQuery;
        if (hints != null && hints.isAllowWeb()) {
            prefetched = matchingPrefetchedWebContents(metaHints, primaryQuery, prefetchLimit);
            if (prefetched.isEmpty() && finalQuery != null && !finalQuery.isBlank()
                    && !logicalQuery(finalQuery).equals(logicalQuery(primaryQuery))) {
                prefetched = matchingPrefetchedWebContents(metaHints, finalQuery, prefetchLimit);
                prefetchQuery = finalQuery;
            }
            // Legacy in-process FORCE_LIGHT callers can supply snippets without identity metadata.
            // A partially supplied or mismatched identity never enters this compatibility path.
            if (prefetched.isEmpty() && forceLightSearchMode && route == null && metaHints != null
                    && !metaHints.containsKey("prefetch.web.query") && !metaHints.containsKey("prefetch.web.queryHash")
                    && !metaHints.containsKey("web.chatWorkflowPreparedQueryHash")) {
                prefetched = prefetchedWebContents(metaHints, prefetchLimit, true);
            }
        }
        List<ScopedEntity> comparisonOperands = request.useWebOnly() && !forceLightSearchMode
                && approvedToolWebEvidence == null && !prefetched.isEmpty()
                && route == DynamicRagRoute.WEB_SEARCH_RAG
                ? comparisonOperands(finalQuery) : List.of();
        List<Content> comparisonPrefetch = prefetched;
        List<ScopedEntity> missingOperands = comparisonOperands.stream()
                .filter(entity -> comparisonPrefetch.stream().noneMatch(doc -> mentionsWithLocator(doc, entity))).toList();
        if (approvedToolWebEvidence == null && !prefetched.isEmpty()
                && (forceLightSearchMode || route == DynamicRagRoute.LITE_RAG
                    || (route == DynamicRagRoute.WEB_SEARCH_RAG
                        && (queries.size() == 1 || (prefetched.size() >= 3 && missingOperands.isEmpty()))))) {
            TraceStore.put("retrieval.web.matchedPrefetch.used", true);
            TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
            TraceStore.inc("rag.dynamic.dedupedCount");
            if (forceLightSearchMode) {
                TraceStore.put("search.mode.lightPrefetch.hybridBypass", true);
                TraceStore.put("search.mode.lightPrefetch.hybridBypass.count", prefetched.size());
                TraceStore.put("search.mode.lightPrefetch.hybridBypass.reason", "prefetched_web_evidence");
            }
            var reused = queries.size() == 1
                    ? recoverComparisonGap(request, primaryQuery, prefetchQuery, prefetched, comparisonOperands,
                            missingOperands, webSearchRetriever, optionalFallback)
                    : prefetched;
            return new PrimaryResult(reused, route == DynamicRagRoute.LITE_RAG);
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
                    if (!prefetched.isEmpty() && logicalQuery(branch).equals(logicalQuery(prefetchQuery))) {
                        TraceStore.put("rag.dynamic.duplicateSearchSuppressed", true);
                        TraceStore.inc("rag.dynamic.dedupedCount");
                        continue;
                    }
                    if (com.example.lms.service.guard.PIISanitizer.containsPrivateData(branch)) continue;
                    if (Boolean.TRUE.equals(TraceStore.get("web.hardDown"))
                            || WebSearchRetriever.hasTerminalProviderReceipt()) break;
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
            try {
                fused = hybrid.retrieve(hasPlan ? queries : request.planned(), plateLimit, sessionIdLong, metaHints);
            } catch (RuntimeException failure) {
                com.example.lms.llm.TimedChatModelCaller.rethrowIfCancelledOrTerminal(failure);
                var budget = SelfAskSearchBudget.current();
                if (budget == null || budget.requested() != com.example.lms.domain.enums.ExecutionMode.SELF_ASK
                        || prefetched.isEmpty() || WebSearchRetriever.hasTerminalProviderReceipt()) throw failure;
                // Reuse only the request-bound base evidence. Ranking and verification still run downstream.
                budget.fallbackToMatchedPrefetch();
                TraceStore.put("retrieval.web.failedSoftly", true);
                TraceStore.put("retrieval.web.matchedPrefetch.used", true);
                return new PrimaryResult(prefetched, true);
            }
        }
        if (approvedToolWebEvidence != null) return new PrimaryResult(fused, false);
        if (prefetched.isEmpty()) {
            if (request.useWebOnly() && !forceLightSearchMode && route == DynamicRagRoute.WEB_SEARCH_RAG
                    && queries.size() == 1 && fused != null && !fused.isEmpty()) {
                var operands = comparisonOperands(finalQuery);
                if (operands.size() == 2) {
                    var missing = operands.stream()
                            .filter(operand -> fused.stream().noneMatch(doc -> mentionsWithLocator(doc, operand)))
                            .toList();
                    return new PrimaryResult(recoverComparisonGap(request, primaryQuery, primaryQuery, fused,
                            operands, missing, webSearchRetriever, optionalFallback), false);
                }
            }
            return new PrimaryResult(fused, false);
        }
        TraceStore.put("retrieval.web.matchedPrefetch.used", true);
        if (fused == null || fused.isEmpty()) return new PrimaryResult(prefetched, false);
        return new PrimaryResult(mergePrefetch(prefetched, fused, comparisonOperands, missingOperands, plateLimit), false);
    }

    private static List<ScopedEntity> comparisonOperands(String question) {
        var intent = QueryIntentSignals.analyze(question);
        if (!intent.hasExternalComparisonCue() || intent.comparisonOperands().size() < 2) return List.of();
        String scope = Objects.toString(intent.domain(), "");
        return intent.comparisonOperands().stream().map(name -> new ScopedEntity(scope, name)).toList();
    }

    private static List<Content> recoverComparisonGap(Request request, String primaryQuery, String prefetchQuery,
            List<Content> prefetched, List<ScopedEntity> operands, List<ScopedEntity> missing,
            ContentRetriever webSearch, BooleanSupplier optionalFallback) {
        if (operands.size() != 2 || missing.size() > 1 || request.limit() < 2) return prefetched;
        WebSearchRetriever authorityRetriever = webSearch instanceof WebSearchRetriever standard ? standard : null;
        ScopedEntity authorityTarget = missing.isEmpty()
                ? missingOfficialOperand(request, prefetched, operands, authorityRetriever) : null;
        boolean authorityGap = authorityTarget != null;
        if (missing.isEmpty() && !authorityGap) return prefetched;
        ScopedEntity target = authorityGap ? authorityTarget : missing.get(0);
        if (authorityGap) TraceStore.put("rag.dynamic.comparisonAuthorityGap", true);
        var hints = request.hints();
        var metadata = request.metadata();
        var guard = GuardContextHolder.get();
        var searchMode = Objects.toString(metadata.get("searchMode"), "");
        if (request.lowBudget() || hints.isStrikeMode() || hints.isBypassMode() || webHardDown(hints)
                || webSearch == null || "OFF".equalsIgnoreCase(searchMode) || "FORCE_LIGHT".equalsIgnoreCase(searchMode)
                || (guard != null && (guard.isOfficialOnly() || guard.getDomainProfile() != null))
                || Boolean.parseBoolean(Objects.toString(metadata.get("officialOnly"), "false"))
                || metadata.get("domainProfile") != null
                || WebSearchRetriever.hasTerminalProviderReceipt()
                || "live".equals(TraceStore.get("web.codex.control"))
                || "only".equals(TraceStore.get("web.codex.control"))
                // The standard retriever cannot enforce an explicitly pinned prefetch scope.
                || !canonicalScopeValues(metadata.get("webProviders")).isEmpty()
                || !canonicalScopeValues(metadata.get("webFilterScope")).isEmpty()
                || !canonicalScopeValues(metadata.get("webFreshness")).isEmpty()) {
            TraceStore.put("rag.dynamic.comparisonGapSearch", "search_policy");
            return prefetched;
        }

        String alternate = target.searchTerms();
        if (authorityGap) alternate += target.name().matches("(?s).*\\p{IsHangul}.*") ? " 공식 자료" : " official sources";
        if (logicalQuery(alternate).equals(logicalQuery(primaryQuery))
                || logicalQuery(alternate).equals(logicalQuery(prefetchQuery))
                || !SearchQueryConstraints.preserves(request.query(), alternate)
                || !SearchQueryConstraints.preserves(primaryQuery, alternate)
                || ConstraintRoutingResolver.hasExplicitWebSearchProhibition(request.query())
                || PIISanitizer.containsPrivateData(request.query()) || PIISanitizer.containsPrivateData(alternate)) {
            TraceStore.put("rag.dynamic.comparisonGapSearch", "query_constraints");
            return prefetched;
        }

        var current = TimeBudgetContext.get();
        if (Thread.currentThread().isInterrupted() || (current != null && current.cancelled())) {
            throw new java.util.concurrent.CancellationException("comparison search cancelled");
        }
        long configured = Math.min(1_500L, Objects.requireNonNullElse(hints.getWebBudgetMs(), 1_500L));
        long budget = TimeBudgetContext.capOptionalWaitMillis(configured, 5_000L);
        var searchBudget = SelfAskSearchBudget.current();
        if (budget < 600L || !optionalFallback.getAsBoolean()
                || searchBudget == null || !searchBudget.tryDistinctExpansion(prefetchQuery, alternate)) {
            TraceStore.put("rag.dynamic.comparisonGapSearch", "budget_or_policy");
            return prefetched;
        }

        var scopedMetadata = new LinkedHashMap<>(metadata);
        scopedMetadata.keySet().removeIf(key -> key.startsWith("prefetch.web."));
        scopedMetadata.put("webBudgetMs", budget);
        scopedMetadata.put("enableSelfAsk", "false");
        var query = QueryUtils.buildQuery(alternate, request.sessionId(), null, scopedMetadata);
        var previous = TimeBudgetContext.scopedBudget();
        Object reserve = TraceStore.get("web.answerReserveMs");
        // The child deadline has already deducted the question's answer reserve.
        TimeBudgetContext.set(current == null ? new TimeBudget(budget) : current.cappedTo(budget));
        TraceStore.putInternal("web.answerReserveMs", 0L);
        try {
            ChatRunExecutionContext.reportRagStage("search_expansion_started",
                    authorityGap ? "missing official comparison evidence" : "missing comparison operand");
            List<Content> found;
            if (authorityGap) {
                TraceStore.inc("rag.dynamic.searchCalls");
                found = authorityRetriever.retrieveComparisonAuthority(query).stream()
                        .filter(doc -> mentionsWithLocator(doc, target))
                        .filter(authorityRetriever::isCleanOfficialComparisonSource).toList();
            } else {
                found = searchWeb(query, false, null, webSearch);
            }
            if (found == null || found.stream().noneMatch(doc -> mentionsWithLocator(doc, target))) {
                TraceStore.put("rag.dynamic.comparisonGapSearch", authorityGap ? "authority_not_found" : "no_complement");
                return prefetched;
            }
            TraceStore.put("rag.dynamic.comparisonGapSearch", authorityGap ? "authority_recovered" : "recovered");
            return mergePrefetch(prefetched, found, operands, List.of(target), request.limit());
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            TraceStore.put("rag.dynamic.comparisonGapSearch", "search_unavailable");
            return prefetched;
        } finally {
            TraceStore.putInternal("web.answerReserveMs", reserve);
            if (previous == null) TimeBudgetContext.clear();
            else TimeBudgetContext.set(previous);
        }
    }

    private static ScopedEntity missingOfficialOperand(Request request, List<Content> prefetched,
            List<ScopedEntity> operands, WebSearchRetriever retriever) {
        var intent = QueryIntentSignals.analyze(request.query());
        var guard = GuardContextHolder.get();
        if (retriever == null || !intent.comparisonOnly() || intent.hasNegationOrException()
                || org.springframework.util.StringUtils.hasText(intent.conditionQualifier())
                || QueryRiskClassifier.classify(request.query(), null) == RiskBand.HIGH
                || (guard != null && guard.isSensitiveTopic())) {
            return null;
        }
        try {
            if (!retriever.comparisonSourcesUncertain(prefetched)) return null;
            var official = prefetched.stream().filter(retriever::isCleanOfficialComparisonSource).toList();
            return operands.stream()
                    .filter(operand -> official.stream().noneMatch(doc -> mentionsWithLocator(doc, operand)))
                    .findFirst().orElse(null);
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException unavailable) {
            TraceStore.put("rag.dynamic.comparisonGapSearch", "authority_unavailable");
            return null;
        }
    }

    private static boolean webHardDown(OrchestrationHints hints) {
        return hints.isWebRateLimited()
                || Boolean.TRUE.equals(TraceStore.get("web.hardDown"))
                || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited.effective"))
                || Boolean.TRUE.equals(TraceStore.get("orch.webRateLimited"))
                || TraceStore.getLong("web.await.skipped.count") >= 2
                || List.of("webSearch.providerFailureClass", "webSearch.failureClass", "web.failureClass",
                        "web.naver.failureClass", "web.brave.failureReason", "web.brave.httpStatus",
                        "web.analyze.plannedSearch.failureReason", "web.analyze.partialSearch.failureReason",
                        "web.analyze.fallbackSearch.failureReason").stream()
                        .map(key -> Objects.toString(TraceStore.get(key), "").toLowerCase(Locale.ROOT))
                        .anyMatch(status -> status.contains("auth") || status.contains("rate_limit")
                                || status.contains("rate-limit") || status.matches("(?:http-)?(?:401|403|429)"));
    }


    private static boolean mentionsWithLocator(Content doc, ScopedEntity entity) {
        return RagEvidenceAttributionService.publicWebLocatorKey(doc) != null
                && entity.isMentionedIn(doc.textSegment().text());
    }

    private static List<Content> mergePrefetch(List<Content> prefetched, List<Content> fused,
            List<ScopedEntity> comparisonOperands, List<ScopedEntity> missingOperands, int plateLimit) {
        if (plateLimit >= 2 && !missingOperands.isEmpty()) {
            var complementary = fused.stream()
                    .filter(doc -> missingOperands.stream().anyMatch(entity -> mentionsWithLocator(doc, entity)))
                    .findFirst();
            if (complementary.isPresent()) {
                var carried = prefetched.stream().filter(doc -> comparisonOperands.stream()
                        .anyMatch(entity -> !missingOperands.contains(entity) && mentionsWithLocator(doc, entity)))
                        .findFirst().orElse(prefetched.get(0));
                TraceStore.put("rag.dynamic.comparisonEvidenceRecovered", true);
                return java.util.stream.Stream.concat(java.util.stream.Stream.of(carried, complementary.get()),
                        java.util.stream.Stream.concat(prefetched.stream(), fused.stream()))
                        .distinct().limit(plateLimit).toList();
            }
        }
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
            if (WebSearchRetriever.hasTerminalProviderReceipt()) return List.of();
        }
        if (standard == null) return List.of();
        try {
            TraceStore.inc("rag.dynamic.searchCalls");
            List<Content> retrieved = standard.retrieve(query);
            return retrieved == null ? List.of() : retrieved;
        } catch (java.util.concurrent.CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException failure) {
            // Keep default web search fail-soft so LLM general-knowledge answers are never aborted.
            ChatWorkflowTraceSuppressions.traceSuppressed("retrieval.standardWeb", failure);
            TraceStore.put("retrieval.web.failedSoftly", true);
            return List.of();
        }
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

        boolean terminalProviderReceipt = WebSearchRetriever.hasTerminalProviderReceipt();
        if (terminalProviderReceipt && approvedToolWebEvidence == null && (fused == null || fused.isEmpty())
                && hints != null && hints.isAllowWeb()) {
            WebSearchRetriever.recordTerminalStopIfMissing();
        }
        if (approvedToolWebEvidence == null
                && !request.useWebOnly()
                && !preLlmRetrievalBudgetLow && (fused == null || fused.isEmpty()) && hints != null && hints.isAllowWeb()
                && !webHardDownNow && !terminalProviderReceipt && optionalFallback.getAsBoolean()) {
            try {
                TraceStore.put("fallback.webOnly", true);
                var qObj = QueryUtils.buildQuery(finalQuery, sessionIdLong, null, metaHints);
                List<Content> webOnly = null;
                if (shouldUseAnalyzeWeb(metaHints) && analyzeWebSearchRetriever != null) {
                    try {
                        TraceStore.inc("rag.dynamic.searchCalls");
                        webOnly = analyzeWebSearchRetriever.retrieve(qObj);
                    } catch (java.util.concurrent.CancellationException cancelled) {
                        throw cancelled;
                    } catch (Exception e) {
                        TraceStore.put("fallback.webOnly.analyzeError", SafeRedactor.traceLabelOrFallback(e.getMessage(), ""));
                    }
                }
                if ((webOnly == null || webOnly.isEmpty())
                        && !WebSearchRetriever.hasTerminalProviderReceipt()
                        && webSearchRetriever != null) {
                    TraceStore.inc("rag.dynamic.searchCalls");
                    webOnly = webSearchRetriever.retrieve(qObj);
                }
                if (webOnly != null && !webOnly.isEmpty()) {
                    fused = webOnly;
                    TraceStore.put("fallback.webOnly.count", webOnly.size());
                }
            } catch (java.util.concurrent.CancellationException cancelled) {
                throw cancelled;
            } catch (Exception e) {
                TraceStore.put("fallback.webOnly.error", SafeRedactor.traceLabelOrFallback(e.getMessage(), ""));
            }
        } else if ((fused == null || fused.isEmpty()) && (webHardDownNow || terminalProviderReceipt)) {
            try {
                TraceStore.put("fallback.webOnly.skipped", true);
                TraceStore.put("fallback.webOnly.skipped.reason",
                        terminalProviderReceipt ? "terminalProviderReceipt" : "webHardDown");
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
                || !(metaHints.get("prefetch.web.query") instanceof String prepared)) {
            return java.util.List.of();
        }
        String exactPrepared = prepared.trim();
        String exactQuery = query.trim();
        if (exactPrepared.isEmpty() || !exactPrepared.equals(exactQuery)
                || !preparedWorkflowHashMatches(metaHints, exactPrepared)
                || !prefetchDiagnosticHashMatches(metaHints, prepared)
                || !prefetchScopeMatches(metaHints, "providerScope", "webProviders")
                || !prefetchScopeMatches(metaHints, "searchMode", "searchMode")
                || !prefetchScopeMatches(metaHints, "filterScope", "webFilterScope")
                || !prefetchScopeMatches(metaHints, "freshness", "webFreshness")) {
            return java.util.List.of();
        }
        return prefetchedWebContents(metaHints, limit, false);
    }

    private static boolean preparedWorkflowHashMatches(Map<String, Object> metadata, String exactPrepared) {
        String expected = HashUtil.sha256(exactPrepared);
        if (expected == null || expected.isBlank()) {
            return false;
        }
        if (expected.equals(metadata.get("web.chatWorkflowPreparedQueryHash"))) {
            return true;
        }
        Object plural = metadata.get("web.chatWorkflowPreparedQueryHashes");
        if (plural instanceof Iterable<?> iterable) {
            for (Object item : iterable) {
                if (expected.equals(item)) {
                    return true;
                }
            }
        } else if (plural instanceof Object[] array) {
            for (Object item : array) {
                if (expected.equals(item)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static boolean prefetchDiagnosticHashMatches(Map<String, Object> metadata, String prepared) {
        Object supplied = metadata.get("prefetch.web.queryHash");
        if (supplied == null) {
            return true;
        }
        String value = String.valueOf(supplied);
        return Objects.equals(value, SafeRedactor.hashValue(prepared))
                || Objects.equals(value, SafeRedactor.hashValue(prepared.trim()));
    }

    private static boolean prefetchScopeMatches(Map<String, Object> metadata, String prefetchKey, String currentKey) {
        String key = "prefetch.web." + prefetchKey;
        if ("searchMode".equals(prefetchKey)
                && metadata.get("prefetch.web.snippets") instanceof ChatService.ScopedPrefetch prepared) {
            if (prepared.mode == null) return false;
            var actual = canonicalScopeValues(prepared.mode.name());
            return (!metadata.containsKey(key) || actual.equals(canonicalScopeValues(metadata.get(key))))
                    && actual.equals(canonicalScopeValues(metadata.get(currentKey)));
        }
        // An absent stored scope is only compatible with an unscoped request.
        return canonicalScopeValues(metadata.get(key)).equals(canonicalScopeValues(metadata.get(currentKey)));
    }

    private static List<String> canonicalScopeValues(Object raw) {
        if (raw == null) {
            return List.of();
        }
        java.util.ArrayList<String> values = new java.util.ArrayList<>();
        if (raw instanceof java.util.Collection<?> collection) {
            for (Object value : collection) {
                if (value != null) {
                    values.add(String.valueOf(value));
                }
            }
        } else if (raw instanceof Object[] array) {
            for (Object value : array) {
                if (value != null) {
                    values.add(String.valueOf(value));
                }
            }
        } else {
            values.addAll(java.util.Arrays.asList(String.valueOf(raw).split("[,;]")));
        }
        return values.stream()
                .map(String::trim)
                .filter(value -> !value.isBlank())
                .map(value -> value.toLowerCase(Locale.ROOT))
                .distinct()
                .sorted()
                .toList();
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
        java.util.Map<dev.langchain4j.rag.content.ContentMetadata, Object> contentMetadata = java.util.Map.of();
        if (value instanceof Content content) {
            snippet = contentText(content);
            if (content.textSegment() != null && content.textSegment().metadata() != null) {
                metadata.putAll(content.textSegment().metadata().toMap());
            }
            if (content.metadata() != null) {
                contentMetadata = content.metadata();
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
        String retainedResult = snippet;
        snippet = snippet.trim();

        String sourceUrl = declaredPrefetchUrl(metadata);
        if (sourceUrl == null) {
            sourceUrl = prefetchedWebSourceUrl(snippet);
        }
        if (sourceUrl == null) {
            sourceUrl = RagEvidenceAttributionService.firstUrlFromText(snippet);
        }
        sourceUrl = HtmlTextUtil.normalizeUrl(sourceUrl);
        if (!isWebUrl(sourceUrl)) {
            return null;
        }
        metadata.put("url", sourceUrl);
        metadata.putIfAbsent("source", sourceUrl);
        if (HybridWebSearchProvider.isAdoptedOpenAiSnippet(retainedResult, sourceUrl)) {
            metadata.put("openaiAdopted", "true");
            metadata.put("provider", "openai");
        }
        var publishedAt = HybridWebSearchProvider.exaPublicationTime(retainedResult, sourceUrl);
        if (publishedAt != null) {
            metadata.put("publishedAt", publishedAt.toString());
            snippet = "Article publication time (Exa, UTC): " + publishedAt + "\n" + snippet;
        }
        copyMetadataAliasIfAbsent(metadata, "retrieval_lane", "retrievalLane", "lane", "query_branch");
        metadata.putIfAbsent("retrieval_lane", "prefetch.web");
        metadata.putIfAbsent("prefetch.web.source", "controller_prefetch");
        var segment = dev.langchain4j.data.segment.TextSegment.from(
                snippet, dev.langchain4j.data.document.Metadata.from(metadata));
        return contentMetadata.isEmpty() ? Content.from(segment) : Content.from(segment, contentMetadata);
    }

    private static String contentText(Content content) {
        return content == null || content.textSegment() == null ? null : content.textSegment().text();
    }

    private static String structuredSnippetText(java.util.Map<?,?> structured) {
        String direct = firstStructuredText(structured);
        if (direct != null) {
            return direct;
        }
        for (String key : STRUCTURED_CONTAINER_KEYS) {
            if (structuredValue(structured, key) instanceof java.util.Map<?,?> nested) {
                String nestedText = firstStructuredText(nested);
                if (nestedText != null) {
                    return nestedText;
                }
            }
        }
        return null;
    }

    private static String firstStructuredText(java.util.Map<?,?> structured) {
        for (String key : STRUCTURED_TEXT_KEYS) {
            Object value = structuredValue(structured, key);
            if (value instanceof CharSequence text && !text.toString().isBlank()) {
                return text.toString();
            }
        }
        return null;
    }

    private static Object structuredValue(java.util.Map<?,?> structured, String wantedKey) {
        Object direct = structured.get(wantedKey);
        if (direct != null) {
            return direct;
        }
        for (java.util.Map.Entry<?,?> entry : structured.entrySet()) {
            if (entry.getKey() != null && String.valueOf(entry.getKey()).trim().equalsIgnoreCase(wantedKey)) {
                return entry.getValue();
            }
        }
        return null;
    }

    private static void copyStructuredPrefetchMetadata(
            java.util.Map<String, Object> target,
            java.util.Map<?,?> structured) {
        for (String key : STRUCTURED_CONTAINER_KEYS) {
            if (structuredValue(structured, key) instanceof java.util.Map<?,?> nested) {
                if (structuredValue(nested, "metadata") instanceof java.util.Map<?,?> nestedMetadata) {
                    copyMetadataEntries(target, nestedMetadata);
                }
                copyMetadataEntries(target, nested);
            }
        }
        if (structuredValue(structured, "metadata") instanceof java.util.Map<?,?> directMetadata) {
            copyMetadataEntries(target, directMetadata);
        }
        copyMetadataEntries(target, structured);
        copyMetadataAliasIfAbsent(target, "title", "document_title", "documentTitle", "name");
    }

    private static void copyMetadataEntries(java.util.Map<String, Object> target, java.util.Map<?,?> source) {
        for (java.util.Map.Entry<?,?> entry : source.entrySet()) {
            if (entry.getKey() == null || entry.getValue() == null) {
                continue;
            }
            String key = String.valueOf(entry.getKey()).trim();
            String lowerKey = key.toLowerCase(Locale.ROOT);
            if (key.isBlank() || STRUCTURED_TEXT_KEYS.contains(lowerKey)
                    || STRUCTURED_CONTAINER_KEYS.contains(lowerKey) || "metadata".equals(lowerKey)
                    || sensitiveMetadataKey(lowerKey)) {
                continue;
            }
            Object value = metadataValue(entry.getValue());
            if (value != null) {
                target.put(key, value);
            }
        }
    }

    private static Object metadataValue(Object value) {
        if (value instanceof String || value instanceof java.util.UUID || value instanceof Integer
                || value instanceof Long || value instanceof Float || value instanceof Double) {
            return value;
        }
        if (value instanceof CharSequence || value instanceof Boolean || value instanceof Character
                || value instanceof Enum<?> || value instanceof java.net.URI || value instanceof java.net.URL
                || value instanceof Number) {
            return String.valueOf(value);
        }
        return null;
    }

    private static boolean sensitiveMetadataKey(String lowerKey) {
        return lowerKey.contains("secret") || lowerKey.contains("token") || lowerKey.contains("password")
                || lowerKey.contains("credential") || lowerKey.contains("apikey") || lowerKey.contains("api_key");
    }

    private static void copyMetadataAliasIfAbsent(java.util.Map<String, Object> metadata,
                                                  String canonicalKey, String... aliases) {
        if (metadata.get(canonicalKey) != null) {
            return;
        }
        for (String alias : aliases) {
            Object value = metadata.get(alias);
            if (value != null) {
                metadata.put(canonicalKey, value);
                return;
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
