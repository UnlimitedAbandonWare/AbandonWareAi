package com.abandonware.ai.agent.tool;

import ai.abandonware.nova.orch.failpattern.FailurePatternMemoryService;
import com.abandonware.ai.agent.consent.ConsentContext;
import com.abandonware.ai.agent.consent.ConsentService;
import com.abandonware.ai.agent.consent.ConsentToken;
import com.abandonware.ai.agent.contract.ToolManifestCatalog;
import com.abandonware.ai.agent.contract.ToolManifestEntry;
import com.abandonware.ai.agent.contract.ToolManifestSnapshot;
import com.abandonware.ai.agent.policy.ToolPolicyEnforcer;
import com.abandonware.ai.agent.trace.AgentBreadcrumbMemory;
import com.abandonware.ai.agent.tool.annotations.RequiresScopes;
import com.abandonware.ai.agent.tool.request.ToolContext;
import com.abandonware.ai.agent.tool.request.ToolRequest;
import com.abandonware.ai.agent.tool.response.ToolResponse;
import com.example.lms.debug.DebugEventLevel;
import com.example.lms.debug.DebugEventStore;
import com.example.lms.debug.DebugProbeType;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.trace.DecisiveChangeRecorder;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.trace.TraceContext;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;

import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.WeakHashMap;

public class AgentToolInvoker {
    private static final Set<String> TURN_CACHE_EXCLUDED_TOOLS = Set.of(
            "web.search", "trace.snapshot", "ops.snapshot", "debug.trace.lookup");
    private static final Set<String> PROMPT_EVIDENCE_ALLOWED_TOOLS = Set.of(
            "web.search", "kg.query");
    private static final int DEFAULT_REFERENCE_THRESHOLD_BYTES = 4096;
    private static final int MAX_TURN_CACHE_ENTRIES = 32;

    private final ToolRegistry registry;
    private final ToolManifestCatalog catalog;
    private final ToolPolicyEnforcer policy;
    private final ObjectProvider<ConsentService> consentService;
    private final ObjectProvider<DebugEventStore> debugEvents;
    private final AgentToolArtifactWriter artifactWriter;
    private final ObjectProvider<FailurePatternMemoryService> failurePatternMemory;
    private final Map<TraceContext, Map<String, Map<String, Object>>> turnReadOnlyCache =
            Collections.synchronizedMap(new WeakHashMap<>());

    @Value("${agent.tools.response.max-inline-bytes:65536}")
    private int configuredMaxInlineBytes = 65536;

    @Value("${agent.tools.response.reference-threshold-bytes:4096}")
    private int configuredReferenceThresholdBytes = DEFAULT_REFERENCE_THRESHOLD_BYTES;

    public AgentToolInvoker(ToolRegistry registry,
                            ToolManifestCatalog catalog,
                            ToolPolicyEnforcer policy,
                            ObjectProvider<ConsentService> consentService,
                            ObjectProvider<DebugEventStore> debugEvents,
                            AgentToolArtifactWriter artifactWriter) {
        this(registry, catalog, policy, consentService, debugEvents, artifactWriter, null);
    }

    public AgentToolInvoker(ToolRegistry registry,
                            ToolManifestCatalog catalog,
                            ToolPolicyEnforcer policy,
                            ObjectProvider<ConsentService> consentService,
                            ObjectProvider<DebugEventStore> debugEvents,
                            AgentToolArtifactWriter artifactWriter,
                            ObjectProvider<FailurePatternMemoryService> failurePatternMemory) {
        this.registry = registry;
        this.catalog = catalog;
        this.policy = policy;
        this.consentService = consentService;
        this.debugEvents = debugEvents;
        this.artifactWriter = artifactWriter;
        this.failurePatternMemory = failurePatternMemory;
    }

    public Map<String, Object> invoke(String toolId,
                                      Map<String, Object> input,
                                      ToolContext context,
                                      boolean adminAuthorized) {
        return invokeInternal(toolId, input, context, adminAuthorized, null);
    }

    /** Internal synchronous evidence delivery; the public envelope remains diagnostic-only. */
    public Map<String, Object> invokeForPrompt(String toolId, Map<String, Object> input,
            ToolContext context, boolean adminAuthorized,
            java.util.function.Consumer<List<dev.langchain4j.rag.content.Content>> evidenceSink) {
        String normalizedId = toolId == null ? "" : toolId.trim();
        if (!PROMPT_EVIDENCE_ALLOWED_TOOLS.contains(normalizedId)) {
            throw ToolInvocationException.badRequest("prompt_tool_not_supported");
        }
        return invokeInternal(normalizedId, input, context, adminAuthorized, java.util.Objects.requireNonNull(evidenceSink));
    }

    public AgentToolArtifactWriter artifactWriter() {
        return artifactWriter;
    }

    public boolean webSearchEnabled() {
        ToolManifestEntry entry = catalog.load().entry("web.search");
        return entry != null && entry.enabled();
    }

    private Map<String, Object> invokeInternal(String toolId, Map<String, Object> input,
            ToolContext context, boolean adminAuthorized,
            java.util.function.Consumer<List<dev.langchain4j.rag.content.Content>> evidenceSink) {
        final TraceContext requestTrace = TraceContext.current();
        long started = System.nanoTime();
        long startedMillis = System.currentTimeMillis();
        String id = toolId == null ? "" : toolId.trim();
        if (id.isBlank()) {
            throw ToolInvocationException.badRequest("missing_tool_id");
        }
        String authorizationSource = adminAuthorized ? "ADMIN_TOKEN" : "UNRESOLVED";
        boolean userConsentGranted = false;
        recordAuthorization(adminAuthorized, userConsentGranted, authorizationSource);

        ToolManifestSnapshot snapshot = catalog.load();
        ToolTarget target = resolveTarget(snapshot, id);
        String missingReason = target.missingReason();
        if (missingReason != null) {
            traceInvocation(id, adminAuthorized, false, "POLICY_REJECTED", startedMillis,
                    elapsedMs(started), missingReason, null);
            AgentBreadcrumbMemory.toolInvocation(id, adminAuthorized, false, "POLICY_REJECTED", startedMillis,
                    elapsedMs(started), missingReason, null, input, null, failurePatternMemory());
            emit(id, "tool.invoke.denied", missingReason, adminAuthorized, 0, null);
            throw ToolInvocationException.notFound("tool_" + missingReason);
        }
        ToolManifestEntry entry = target.entry();
        AgentTool tool = target.tool();

        boolean scopesSatisfied = false;
        try {
            AuthorizationDecision authorization = ensureScopes(tool, entry, context, adminAuthorized);
            scopesSatisfied = authorization.scopesSatisfied();
            userConsentGranted = authorization.userConsentGranted();
            authorizationSource = authorization.source();
            recordAuthorization(adminAuthorized, userConsentGranted, authorizationSource);
            if ("trace.snapshot".equals(id) && !adminAuthorized && input != null
                    && "stored_snapshot".equals(java.util.Objects.toString(input.get("mode"), "").trim())) {
                throw ToolInvocationException.forbidden("stored_snapshot_admin_required");
            }
            policy.beforeCall(id, entry, adminAuthorized, scopesSatisfied);
        } catch (ToolInvocationException ex) {
            String status = "missing_consent_service".equals(ex.code()) ? "CONSENT_DENIED" : "POLICY_REJECTED";
            traceInvocation(id, adminAuthorized, scopesSatisfied, status, startedMillis,
                    elapsedMs(started), ex.code(), ex);
            AgentBreadcrumbMemory.toolInvocation(id, adminAuthorized, scopesSatisfied, status, startedMillis,
                    elapsedMs(started), ex.code(), ex, input, null, failurePatternMemory());
            emit(id, "tool.invoke.denied", ex.code(), adminAuthorized, elapsedMs(started), null);
            throw ex;
        }

        Map<String, Object> safeInput = input == null ? Map.of() : input;
        String opIdHash = "hash:" + SafeRedactor.hashValue(id + ":" + startedMillis + ":" + started).substring(0, 12);
        boolean toolStartedEmitted = false;
        try {
            ToolContext safeContext = context == null ? new ToolContext("internal-agent", new ConsentToken("internal-agent")) : context;
            boolean webSearch = "web.search".equals(id);
            boolean explicitFreshRequested = Boolean.TRUE.equals(safeInput.get("fresh"))
                    || Boolean.TRUE.equals(safeInput.get("bypassTurnCache"));
            boolean turnCacheEligible = entry.readOnly()
                    && !TURN_CACHE_EXCLUDED_TOOLS.contains(id)
                    && !explicitFreshRequested
                    && evidenceSink == null
                    && TraceContext.isAttached();
            String turnCacheKey = turnCacheEligible
                    ? buildTurnCacheKey(id, adminAuthorized, authorizationSource, safeContext, safeInput)
                    : null;
            if (!entry.readOnly()) {
                // Any mutating tool execution invalidates prior read-only memos in the same turn.
                clearTurnCache(requestTrace);
            } else if (turnCacheKey != null) {
                Map<String, Object> cached = lookupTurnCache(requestTrace, turnCacheKey);
                if (cached != null) {
                    policy.afterCall(id);
                    TraceStore.inc("tool.invoke.dedupReusedCount");
                    cached.put("reusedInTurn", true);
                    cached.put("elapsedMs", elapsedMs(started));
                    return cached;
                }
            }
            if (webSearch) {
                TraceStore.put("agent.acmeGateway.result.reason", null);
                TraceStore.put("web.search.tool.status", null);
                if (Boolean.FALSE.equals(safeContext.extras().get("allowWeb"))
                        || Boolean.FALSE.equals(requestTrace.getFlag("allowWeb"))) {
                    Map<String, Object> skipped = baseResult(id, true, started);
                    skipped.put("executionStatus", "SKIPPED");
                    skipped.put("reasonCode", "web_search_request_disallowed");
                    traceInvocation(id, adminAuthorized, scopesSatisfied, "SKIPPED", startedMillis,
                            elapsedMs(started), "web_search_request_disallowed", null);
                    return skipped;
                }
            }
            toolStartedEmitted = true;
            ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                    "TOOL_STARTED", "STARTED", "tool:" + id, opIdHash, null, null, startedMillis,
                    null, null, null, null, null,
                    "도구 '" + id + "' 실행을 시작했습니다."));
            ToolResponse response = tool.execute(new ToolRequest(safeInput, safeContext));
            if (response == null) {
                throw ToolInvocationException.failed("tool_result_invalid");
            }
            long remainingMillis = TraceContext.current().remainingMillis();
            boolean budgetBounded = remainingMillis != Long.MAX_VALUE;
            boolean budgetExceeded = remainingMillis == 0L;
            if ((budgetExceeded && entry.readOnly()) || (webSearch
                    && (com.abandonware.ai.agent.integrations.AcmeAICoreGateway.remainingMillis() <= 0
                        || TraceContext.current() != requestTrace))) {
                throw new ToolInvocationException(408, "tool_budget_exhausted");
            }
            String executionStatus = webSearch ? webExecutionStatus() : "OK";
            if (webSearch) TraceStore.put("web.search.tool.status", executionStatus);
            Map<String, Object> sanitizedData = sanitizeMap(response.data(), entry.maxOutputBytes());
            int maxInline = Math.max(1024, Math.min(entry.maxOutputBytes(), configuredMaxInlineBytes <= 0 ? 65536 : configuredMaxInlineBytes));
            int referenceThreshold = entry.returnsLargePayloadByReference()
                    ? Math.min(maxInline, configuredReferenceThresholdBytes <= 0 ? DEFAULT_REFERENCE_THRESHOLD_BYTES : configuredReferenceThresholdBytes)
                    : maxInline;
            byte[] bytes = artifactWriter.toJsonBytes(sanitizedData);

            Map<String, Object> result = baseResult(id, true, started);
            result.put("executionStatus", executionStatus);
            result.put("readOnly", entry.readOnly());
            result.put("risk", entry.risk());
            result.put("policyDecision", "ALLOW");
            result.put("authorizationSource", authorizationSource);
            result.put("userConsentGranted", userConsentGranted);
            result.put("budgetBounded", budgetBounded);
            result.put("resultValidation", "PASSED");
            boolean sourceStale = false;
            // Keep the source-content boundary inline even when metadata moves to an artifact.
            if ("source.map".equals(id) || "repo.scan".equals(id)) {
                Object sourceMap = sanitizedData.get("sourceMap");
                boolean stale = sourceMap instanceof Map<?, ?> map && "stale".equals(map.get("sourceStatus"));
                sourceStale = stale;
                result.put("sourceEvidence", Map.of(
                        "sourceStatus", stale ? "stale" : "source_not_resolved",
                        "sourceContentRead", false,
                        "patchEvidenceReady", false,
                        "requiredEvidence", List.of("activeSourcePath", "fileLine", "sourceSha256",
                                "observedAtUtc", "currentSourceSha256", "acceptance"),
                        "guidance", "Do not claim source was read, verified or applied from structural metadata. "
                                + "Use authorized source-content evidence; require current SHA and target lease/preimage before editing."));
            }
            if (bytes.length > referenceThreshold) {
                result.put("data", Map.of("summary", "payload stored as artifact", "inlineBytes", bytes.length));
                String scopeOwner = resolveScopeOwner(safeContext);
                String rawReq = DecisiveChangeRecorder.activeRequestIdOrEmpty();
                String reqHash = !rawReq.isBlank()
                        ? SafeRedactor.hashValue(rawReq)
                        : "";
                String sessionApiRef = safeContext.sessionId() != null && safeContext.sessionId().matches("[1-9][0-9]{0,18}")
                        ? "/api/chat/sessions/" + safeContext.sessionId() + "/artifacts/tool-response/"
                        : "";
                AgentToolArtifactWriter.ArtifactLifecycleMeta lifecycleMeta =
                        new AgentToolArtifactWriter.ArtifactLifecycleMeta(
                                id, executionStatus, reqHash, sessionApiRef, null);
                if (evidenceSink != null) {
                    try {
                        result.put("artifact", artifactWriter.writeScoped(
                                scopeOwner, "tool-response", id, sanitizedData, lifecycleMeta));
                    } catch (RuntimeException artifactEx) {
                        result.put("artifactWriteFailed", true);
                        TraceStore.put("agent.toolArtifact.failSoft", true);
                    }
                } else {
                    result.put("artifact", artifactWriter.writeScoped(
                            scopeOwner, "tool-response", id, sanitizedData, lifecycleMeta));
                }
                result.put("truncated", true);
            } else {
                if (entry.returnsLargePayloadByReference()) {
                    TraceStore.inc("agent.toolArtifact.smallInlineRetainedCount");
                    DecisiveChangeRecorder.record(
                            DecisiveChangeRecorder.EventType.CONSTRAINT_BYPASSED_SAFELY,
                            "AgentToolInvoker",
                            id,
                            "REFERENCE_FORCED",
                            "INLINE_RETAINED",
                            "payload_below_reference_threshold",
                            "bytes=" + bytes.length + ",threshold=" + referenceThreshold);
                }
                result.put("data", sanitizedData);
                result.put("truncated", false);
            }
            if (budgetExceeded) {
                result.put("budgetExceeded", true);
                result.put("retryRecommended", false);
                TraceStore.put("tool.invoke.budgetExceeded", true);
            }
            policy.afterCall(id);
            long callDurationMs = elapsedMs(started);
            traceInvocation(id, adminAuthorized, scopesSatisfied, executionStatus, startedMillis,
                    callDurationMs, null, null);
            AgentBreadcrumbMemory.toolInvocation(id, adminAuthorized, scopesSatisfied, executionStatus, startedMillis,
                    callDurationMs, null, null, safeInput, sanitizedData, failurePatternMemory());
            emit(id, "tool.invoke." + executionStatus.toLowerCase(java.util.Locale.ROOT),
                    executionStatus.toLowerCase(java.util.Locale.ROOT), adminAuthorized, callDurationMs, null);
            if (!entry.readOnly()) {
                emitVerifiedFileChanges(id, opIdHash, response.data());
            }
            if ("OK".equals(executionStatus)) {
                ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                        "TOOL_COMPLETED", "COMPLETED", "tool:" + id, opIdHash, null, null,
                        System.currentTimeMillis(), null, callDurationMs, "OK", null, null,
                        "도구 '" + id + "' 실행 결과를 확인했습니다."));
            } else if ("FAIL_SOFT".equals(executionStatus)) {
                ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                        "TOOL_FAILED", "FAILED", "tool:" + id, opIdHash, null, null,
                        System.currentTimeMillis(), null, callDurationMs, "FAIL_SOFT", null, null,
                        "도구 '" + id + "' 응답이 제한되어 대체 경로를 확인합니다."));
            }
            if (evidenceSink != null && "OK".equals(executionStatus) && TraceContext.isAttached()
                    && context != null && context.sessionId() != null
                    && (org.slf4j.MDC.get("sessionId") == null
                        || context.sessionId().equals(org.slf4j.MDC.get("sessionId")))
                    && TraceContext.current() == requestTrace
                    && com.abandonware.ai.agent.integrations.AcmeAICoreGateway.remainingMillis() > 0
                    && (ChatRunExecutionContext.current() == null
                        || !ChatRunExecutionContext.current().isCancellationRequested())) {
                evidenceSink.accept("kg.query".equals(id)
                        ? boundedKgEvidence(response.data())
                        : boundedWebEvidence(response.data()));
            }
            if (turnCacheKey != null && "OK".equals(executionStatus) && !budgetExceeded && !sourceStale) {
                storeTurnCache(requestTrace, turnCacheKey, result);
            }
            return result;
        } catch (ToolInvocationException ex) {
            long failDurationMs = elapsedMs(started);
            traceInvocation(id, adminAuthorized, scopesSatisfied, "FAIL", startedMillis,
                    failDurationMs, ex.code(), ex);
            AgentBreadcrumbMemory.toolInvocation(id, adminAuthorized, scopesSatisfied, "FAIL", startedMillis,
                    failDurationMs, ex.code(), ex, safeInput, null, failurePatternMemory());
            emit(id, "tool.invoke.denied", ex.code(), adminAuthorized, failDurationMs, ex);
            if (toolStartedEmitted) {
                ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                        "TOOL_FAILED", "FAILED", "tool:" + id, opIdHash, null, null,
                        System.currentTimeMillis(), null, failDurationMs, ex.code(), null, null,
                        "도구 '" + id + "' 실행 중 오류가 발생했습니다 (" + SafeRedactor.traceLabelOrFallback(ex.code(), "failed") + ")."));
            }
            throw ex;
        } catch (Exception ex) {
            long failDurationMs = elapsedMs(started);
            traceInvocation(id, adminAuthorized, scopesSatisfied, "FAIL", startedMillis,
                    failDurationMs, "tool_execution_failed", ex);
            AgentBreadcrumbMemory.toolInvocation(id, adminAuthorized, scopesSatisfied, "FAIL", startedMillis,
                    failDurationMs, "tool_execution_failed", ex, safeInput, null, failurePatternMemory());
            emit(id, "tool.invoke.error", "tool_execution_failed", adminAuthorized, failDurationMs, ex);
            if (toolStartedEmitted) {
                ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                        "TOOL_FAILED", "FAILED", "tool:" + id, opIdHash, null, null,
                        System.currentTimeMillis(), null, failDurationMs, "tool_execution_failed", null, null,
                        "도구 '" + id + "' 실행이 실패했습니다."));
            }
            throw ToolInvocationException.failed("tool_execution_failed");
        }
    }

    private static String webExecutionStatus() {
        String reason = java.util.Objects.toString(TraceStore.getString("agent.acmeGateway.result.reason"), "");
        if (java.util.Set.of("request-disallowed", "budget-exhausted", "no-eligible-provider").contains(reason))
            return "SKIPPED";
        if (java.util.Set.of("all-providers-failed", "ranking-failure", "ranking-nonresponse").contains(reason))
            return "FAIL_SOFT";
        String status = TraceStore.getString("web.search.tool.status");
        return "FAIL_SOFT".equals(status) || "SKIPPED".equals(status) ? status : "OK";
    }

    private static List<dev.langchain4j.rag.content.Content> boundedWebEvidence(Map<String, Object> data) {
        if (data == null || !(data.get("results") instanceof List<?> rows)) return List.of();
        var evidence = new java.util.ArrayList<dev.langchain4j.rag.content.Content>();
        var seen = new java.util.HashSet<String>();
        for (Object value : rows) {
            if (!(value instanceof Map<?, ?> row) || !(row.get("url") instanceof String rawUrl)
                    || rawUrl.length() > 2048 || !(row.get("snippet") instanceof String snippet)
                    || snippet.isBlank()) continue;
            String url = com.example.lms.service.ChatWorkflow.canonicalEnsembleCitationSource(rawUrl);
            if (url == null || !seen.add(url)) continue;
            String text = snippet.substring(0, Math.min(600, snippet.length()));
            evidence.add(dev.langchain4j.rag.content.Content.from(
                    dev.langchain4j.data.segment.TextSegment.from(text,
                            dev.langchain4j.data.document.Metadata.from(Map.of(
                                    "url", url, "source", url, "retrieval_lane", "web.search")))));
            if (evidence.size() == 3) break;
        }
        return List.copyOf(evidence);
    }

    private static List<dev.langchain4j.rag.content.Content> boundedKgEvidence(Map<String, Object> data) {
        if (data == null) return List.of();
        Object rawRows = data.get("rows") instanceof List<?> r ? r : data.get("results");
        if (!(rawRows instanceof List<?> rows)) return List.of();
        var evidence = new java.util.ArrayList<dev.langchain4j.rag.content.Content>();
        var seen = new java.util.HashSet<String>();
        for (Object value : rows) {
            if (!(value instanceof Map<?, ?> row)) continue;
            Object rawText = row.get("text") != null ? row.get("text") : row.get("snippet");
            if (!(rawText instanceof String textVal) || textVal.isBlank()) continue;
            String sourceId = SafeRedactor.safeMessage(
                    java.util.Objects.toString(row.get("sourceId"), "kg:entity"), 160);
            String trimmed = textVal.substring(0, Math.min(600, textVal.length()));
            if (!seen.add(sourceId + "|" + trimmed)) continue;
            evidence.add(dev.langchain4j.rag.content.Content.from(
                    dev.langchain4j.data.segment.TextSegment.from(trimmed,
                            dev.langchain4j.data.document.Metadata.from(Map.of(
                                    "source", sourceId, "retrieval_lane", "kg.query")))));
            if (evidence.size() == 3) break;
        }
        return List.copyOf(evidence);
    }

    public Map<String, Object> describeTools() {
        ToolManifestSnapshot snapshot = catalog.load();
        List<Map<String, Object>> tools = snapshot.entries().values().stream()
                .map(entry -> resolveTarget(snapshot, entry.id()))
                .map(target -> {
                    ToolManifestEntry entry = target.entry();
                    Map<String, Object> row = new LinkedHashMap<>();
                    row.put("id", entry.id());
                    row.put("enabled", entry.enabled());
                    row.put("registered", target.tool() != null);
                    row.put("description", SafeRedactor.safeMessage(entry.description(), 240));
                    row.put("risk", entry.risk());
                    row.put("readOnly", entry.readOnly());
                    row.put("ownerTokenRequired", entry.ownerTokenRequired());
                    row.put("scopes", entry.scopes());
                    row.put("disabledReason", SafeRedactor.traceLabelOrFallback(entry.disabledReason(), ""));
                    return row;
                })
                .toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("ok", true);
        out.put("resourcePathHash", SafeRedactor.hashValue(snapshot.resourcePath()));
        out.put("resourcePathLength", snapshot.resourcePath() == null ? 0 : snapshot.resourcePath().length());
        out.put("tools", tools);
        out.put("duplicateToolIds", registry.duplicateToolIdCounts());
        out.put("issueCount", snapshot.issues().size());
        out.put("warningCount", snapshot.warnings().size());
        return out;
    }

    /** Resolve the same manifest/implementation identity for inventory and invocation. */
    private ToolTarget resolveTarget(ToolManifestSnapshot snapshot, String id) {
        ToolManifestEntry entry = snapshot.entry(id);
        return new ToolTarget(entry, entry == null ? null : registry.get(id).orElse(null));
    }

    private record ToolTarget(ToolManifestEntry entry, AgentTool tool) {
        private String missingReason() {
            if (entry == null) {
                return "manifest_missing";
            }
            return tool == null ? "registry_missing" : null;
        }
    }

    private AuthorizationDecision ensureScopes(AgentTool tool,
                                               ToolManifestEntry entry,
                                               ToolContext context,
                                               boolean adminAuthorized) {
        RequiresScopes annotation = tool.getClass().getAnnotation(RequiresScopes.class);
        ToolScope[] required = annotation == null ? new ToolScope[0] : annotation.value();
        if (required.length == 0) {
            if (adminAuthorized && entry != null && entry.ownerTokenRequired()) {
                return new AuthorizationDecision(true, false, "ADMIN_TOKEN");
            }
            return new AuthorizationDecision(true, false, "NO_SCOPES_REQUIRED");
        }
        if (adminAuthorized) {
            return new AuthorizationDecision(true, false, "ADMIN_TOKEN");
        }
        ConsentService service = consentService == null ? null : consentService.getIfAvailable();
        if (service == null) {
            throw ToolInvocationException.forbidden("missing_consent_service");
        }
        ToolContext safeContext = context == null ? new ToolContext("internal-agent", null) : context;
        Map<String, Object> attrs = new LinkedHashMap<>();
        attrs.put("toolId", tool.id());
        attrs.put("sessionIdHash", SafeRedactor.hashValue(safeContext.sessionId()));
        attrs.put("debugTrace", safeContext.debugTrace());
        attrs.put("scopes", Arrays.stream(required).map(ToolScope::value).toList());
        service.ensureGranted(safeContext.consent(), required, new ConsentContext(attrs));
        return new AuthorizationDecision(true, true, "CONSENT_GRANT");
    }

    private static void recordAuthorization(boolean adminAuthorized,
                                            boolean userConsentGranted,
                                            String authorizationSource) {
        TraceStore.put("tool.invoke.adminAuthorized", adminAuthorized);
        TraceStore.put("tool.invoke.authorizationSource",
                SafeRedactor.traceLabelOrFallback(authorizationSource, "UNRESOLVED"));
        TraceStore.put("tool.invoke.userConsentGranted", userConsentGranted);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> sanitizeMap(Map<String, Object> data, int maxOutputBytes) {
        Object canonical = canonicalizeInputMap(data == null ? Map.of() : data);
        Object sanitized = SafeRedactor.diagnosticValue("toolResponse", canonical,
                Math.max(256, Math.min(maxOutputBytes, 4000)));
        if (sanitized instanceof Map<?, ?> map) {
            Map<String, Object> out = new LinkedHashMap<>();
            map.forEach((key, value) -> out.put(String.valueOf(key), value));
            return out;
        }
        return Map.of("value", sanitized);
    }

    private static Object canonicalizeInputMap(Object value) {
        if (value instanceof Map<?, ?> map) {
            TreeMap<String, Object> sorted = new TreeMap<>();
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (entry != null && entry.getKey() != null) {
                    sorted.put(String.valueOf(entry.getKey()), canonicalizeInputMap(entry.getValue()));
                }
            }
            return sorted;
        }
        if (value instanceof java.util.Collection<?> collection) {
            java.util.List<Object> list = new java.util.ArrayList<>(collection.size());
            for (Object item : collection) {
                list.add(canonicalizeInputMap(item));
            }
            return list;
        }
        return value;
    }

    private String buildTurnCacheKey(
            String toolId,
            boolean adminAuthorized,
            String authorizationSource,
            ToolContext context,
            Map<String, Object> safeInput) {
        String scopeOwnerHash = SafeRedactor.hashValue(resolveScopeOwner(context));
        String inputHash = SafeRedactor.hashValue(new String(
                artifactWriter.toJsonBytes(safeInput), java.nio.charset.StandardCharsets.UTF_8));
        return toolId + "|" + adminAuthorized + "|" + authorizationSource
                + "|" + scopeOwnerHash + "|" + inputHash;
    }

    private static String resolveScopeOwner(ToolContext context) {
        if (context == null) {
            return "anonymous";
        }
        String sid = java.util.Objects.toString(context.sessionId(), "");
        String consentSession = context.consent() == null ? "" : java.util.Objects.toString(context.consent().sessionId(), "");
        Object ownerHint = context.extras() == null ? null
                : context.extras().getOrDefault("ownerHash", context.extras().get("actorId"));
        return sid + "|" + consentSession + "|" + java.util.Objects.toString(ownerHint, "");
    }

    private Map<String, Object> lookupTurnCache(TraceContext requestTrace, String key) {
        synchronized (turnReadOnlyCache) {
            Map<String, Map<String, Object>> scoped = turnReadOnlyCache.get(requestTrace);
            if (scoped == null) {
                return null;
            }
            Map<String, Object> cached = scoped.get(key);
            return cached == null ? null : deepCopyMap(cached);
        }
    }

    private void storeTurnCache(TraceContext requestTrace, String key, Map<String, Object> result) {
        synchronized (turnReadOnlyCache) {
            Map<String, Map<String, Object>> scoped = turnReadOnlyCache.computeIfAbsent(
                    requestTrace,
                    ignored -> new LinkedHashMap<>(16, 0.75f, true) {
                        @Override
                        protected boolean removeEldestEntry(Map.Entry<String, Map<String, Object>> eldest) {
                            return size() > MAX_TURN_CACHE_ENTRIES;
                        }
                    });
            scoped.put(key, deepCopyMap(result));
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> deepCopyMap(Map<?, ?> source) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (Map.Entry<?, ?> entry : source.entrySet()) {
            if (entry.getKey() != null) {
                out.put(String.valueOf(entry.getKey()), deepCopyValue(entry.getValue()));
            }
        }
        return out;
    }

    private static Object deepCopyValue(Object value) {
        if (value instanceof Map<?, ?> map) {
            return deepCopyMap(map);
        }
        if (value instanceof List<?> list) {
            java.util.List<Object> out = new java.util.ArrayList<>(list.size());
            for (Object item : list) {
                out.add(deepCopyValue(item));
            }
            return java.util.Collections.unmodifiableList(out);
        }
        return value;
    }

    private void clearTurnCache(TraceContext requestTrace) {
        synchronized (turnReadOnlyCache) {
            turnReadOnlyCache.remove(requestTrace);
        }
    }

    private Map<String, Object> baseResult(String toolId, boolean ok, long started) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("ok", ok);
        result.put("toolId", toolId);
        result.put("elapsedMs", elapsedMs(started));
        return result;
    }

    private void emit(String toolId,
                      String fingerprint,
                      String reason,
                      boolean adminAuthorized,
                      long elapsedMs,
                      Throwable error) {
        DebugEventStore store = debugEvents == null ? null : debugEvents.getIfAvailable();
        if (store == null) {
            return;
        }
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("toolId", toolId);
        data.put("reason", reason);
        data.put("adminAuthorized", adminAuthorized);
        data.put("elapsedMs", elapsedMs);
        store.emit(DebugProbeType.ORCHESTRATION,
                error == null ? DebugEventLevel.INFO : DebugEventLevel.WARN,
                fingerprint + ":" + toolId,
                fingerprint,
                "AgentToolInvoker",
                data,
                error);
    }

    private static void traceInvocation(String toolId,
                                        boolean adminAuthorized,
                                        boolean scopesSatisfied,
                                        String status,
                                        long startedMillis,
                                        long elapsedMs,
                                        String failReason,
                                        Throwable error) {
        TraceStore.put("tool.invoke.id", SafeRedactor.traceLabelOrFallback(toolId, "unknown"));
        TraceStore.put("tool.invoke.hasConsent", adminAuthorized || scopesSatisfied);
        TraceStore.put("tool.invoke.start", Math.max(0L, startedMillis));
        TraceStore.put("tool.invoke.status", SafeRedactor.traceLabelOrFallback(status, "unknown"));
        TraceStore.put("tool.invoke.durationMs", Math.max(0L, elapsedMs));
        TraceStore.put("tool.invoke.scopesPassed", scopesSatisfied);
        var receipt = new java.util.LinkedHashMap<String, Object>();
        receipt.put("tool", SafeRedactor.traceLabelOrFallback(toolId, "unknown"));
        receipt.put("status", SafeRedactor.traceLabelOrFallback(status, "unknown"));
        receipt.put("durationMs", Math.max(0L, elapsedMs));
        if (failReason != null && !failReason.isBlank()) {
            receipt.put("reason", SafeRedactor.traceLabelOrFallback(failReason, "unknown"));
        }
        TraceStore.append("tool.invoke.receipts", receipt);
        if (failReason == null || failReason.isBlank()) {
            TraceStore.put("tool.invoke.failReason", null);
            TraceStore.put("tool.invoke.failMsgHash", null);
            return;
        }
        TraceStore.put("tool.invoke.failReason", SafeRedactor.traceLabelOrFallback(failReason, "unknown"));
        String message = error == null ? failReason : error.getMessage();
        TraceStore.put("tool.invoke.failMsgHash", SafeRedactor.hashValue(message));
    }

    private FailurePatternMemoryService failurePatternMemory() {
        if (failurePatternMemory == null) {
            return null;
        }
        try {
            return failurePatternMemory.getIfAvailable();
        } catch (RuntimeException ex) {
            TraceStore.put("agent.breadcrumb.memory.stored", false);
            TraceStore.put("agent.breadcrumb.memory.skipReason", "memory_provider_failed");
            TraceStore.put("agent.breadcrumb.memory.errorType",
                    SafeRedactor.traceLabelOrFallback(ex.getClass().getSimpleName(), "unknown"));
            return null;
        }
    }

    private static void emitVerifiedFileChanges(String toolId, String opIdHash, Map<String, Object> rawData) {
        if (rawData == null || !(rawData.get("changedFiles") instanceof List<?> files) || files.isEmpty()) {
            return;
        }
        int emitted = 0;
        for (Object item : files) {
            if (emitted >= 8 || !(item instanceof Map<?, ?> row)) continue;
            String safePath = row.get("path") instanceof String p
                    ? ChatStreamEvent.ExecutionEventSignal.sanitizeWorkspacePath(p) : null;
            String kind = row.get("changeKind") instanceof String ck
                    && ChatStreamEvent.ExecutionEventSignal.ALLOWED_CHANGE_KINDS.contains(ck) ? ck : null;
            if (safePath == null || kind == null) continue;
            String preSha = validSha256(row.get("preSha256"));
            String postSha = validSha256(row.get("postSha256"));
            boolean verified = switch (kind) {
                case "MODIFIED" -> preSha != null && postSha != null && !preSha.equals(postSha);
                case "ADDED" -> preSha == null && postSha != null && Boolean.TRUE.equals(row.get("preAbsentVerified"));
                case "DELETED" -> preSha != null && postSha == null && Boolean.TRUE.equals(row.get("postAbsentVerified"));
                default -> false;
            };
            if (!verified) continue;
            emitted++;
            ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                    "FILE_CHANGED", "COMPLETED", "tool:" + toolId, opIdHash, null, null,
                    System.currentTimeMillis(), 1, null, "APPLIED", safePath, kind,
                    "소스 파일 '" + safePath + "' 변경(" + kind + ")이 해시 영수증으로 확인되었습니다."));
        }
    }

    private static String validSha256(Object candidate) {
        return candidate instanceof String s && s.matches("^[0-9a-fA-F]{64}$")
                ? s.toLowerCase(java.util.Locale.ROOT) : null;
    }

    private static long elapsedMs(long started) {
        return Math.max(0L, (System.nanoTime() - started) / 1_000_000L);
    }

    private record AuthorizationDecision(
            boolean scopesSatisfied,
            boolean userConsentGranted,
            String source) {
    }
}
