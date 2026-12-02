package ai.abandonware.nova.orch.failpattern.aop;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import ai.abandonware.nova.orch.failpattern.FailurePatternMatch;
import ai.abandonware.nova.orch.failpattern.FailurePatternOrchestrator;
import ai.abandonware.nova.orch.failpattern.PolicyAdjuster;
import com.example.lms.search.TraceStore;
import org.aspectj.lang.ProceedingJoinPoint;
import org.aspectj.lang.annotation.Around;
import org.aspectj.lang.annotation.Aspect;
import org.slf4j.MDC;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * RetrievalOrderService 결과를 "약하게" 조정하는 AOP.
 *
 * <p>코어 로직(서비스 구현) 수정 없이, plan을 reorder/skip해서
 * 실패 소스의 cooldown을 반영한다.
 */
@Aspect
@Order(Ordered.HIGHEST_PRECEDENCE + 115)
public class RetrievalOrderFeedbackAspect {

    private static final String APPLIED_KEY = "retrieval.order.feedback.applied";
    private static final String DISABLED_REASON_KEY = "retrieval.order.feedback.disabledReason";
    private static final String SCOPE_KEY = "retrieval.order.feedback.scope";
    private static final String FOREIGN_BLOCKED_KEY = "retrieval.order.feedback.foreignCooldownBlocked";

    private final PolicyAdjuster adjuster;

    @Autowired(required = false)
    private FailurePatternOrchestrator failurePatterns;

    @Autowired(required = false)
    private NovaFailurePatternProperties failurePatternProperties;

    public RetrievalOrderFeedbackAspect(PolicyAdjuster adjuster) {
        this.adjuster = adjuster;
    }

    @Around("execution(java.util.List *..RetrievalOrderService.decideOrder(..))")
    public Object aroundDecideOrder(ProceedingJoinPoint pjp) throws Throwable {
        Object ret = pjp.proceed();
        if (!(ret instanceof List<?> list) || list.isEmpty()) {
            return ret;
        }

        Map<?, ?> metadata = metadataArgument(pjp.getArgs());
        if (searchOrRetrievalDisabled(metadata)) {
            markBypassed("search_disabled");
            return ret;
        }

        ScopedEvidence evidence = scopedEvidence(metadata);
        if (evidence.sources().isEmpty()) {
            markBypassed("scope_evidence_missing");
            return ret;
        }

        List<Object> raw = new ArrayList<>(list);
        List<Object> adjusted;
        try {
            adjusted = adjuster.adjustOrder(raw);
        } catch (RuntimeException ex) {
            TraceStore.put(APPLIED_KEY, Boolean.FALSE);
            TraceStore.put(DISABLED_REASON_KEY, "adjuster_failed");
            TraceStore.put("retrieval.order.feedback.errorType", ex.getClass().getSimpleName());
            return ret;
        }
        if (adjusted == null || adjusted.equals(list)) {
            return ret;
        }
        if (!adjustmentWithinScopedSources(list, adjusted, evidence.sources())) {
            TraceStore.put(APPLIED_KEY, Boolean.FALSE);
            TraceStore.put(DISABLED_REASON_KEY, "foreign_cooldown_blocked");
            TraceStore.put(FOREIGN_BLOCKED_KEY, Boolean.TRUE);
            return ret;
        }

        TraceStore.put(APPLIED_KEY, Boolean.TRUE);
        TraceStore.put(DISABLED_REASON_KEY, "");
        TraceStore.put(SCOPE_KEY, evidence.scopeLabel());
        TraceStore.put(FOREIGN_BLOCKED_KEY, Boolean.FALSE);
        return adjusted;
    }

    private ScopedEvidence scopedEvidence(Map<?, ?> metadata) {
        Set<String> sources = new LinkedHashSet<>();
        boolean requestEvidence = addTraceEvidence(sources);
        boolean sessionEvidence = false;
        if (!hasFinerScope(metadata)) {
            sessionEvidence = addSessionEvidence(sources);
        }
        String scopeLabel = requestEvidence && sessionEvidence ? "request+session"
                : requestEvidence ? "request"
                : sessionEvidence ? "session"
                : "none";
        return new ScopedEvidence(sources, scopeLabel);
    }

    private boolean addTraceEvidence(Set<String> out) {
        boolean found = false;
        found |= addEvidenceSource(out, TraceStore.get("failpattern.searchRecovery.source"));
        found |= addEvidenceSource(out, TraceStore.get("retrieval.order.failpattern.source"));
        found |= addEvidenceSource(out, TraceStore.get("failpattern.web.starvation.provider"));
        found |= addEvidenceSource(out, TraceStore.get("cfvm.detector.source"));
        return found;
    }

    private boolean addSessionEvidence(Set<String> out) {
        if (failurePatterns == null) {
            return false;
        }
        String sid = safeMdc("sid");
        if (sid == null || sid.isBlank()) {
            return false;
        }
        try {
            long since = System.currentTimeMillis() - feedbackWindowMs();
            List<FailurePatternMatch> matches = failurePatterns.recentMatchesSince(since, sid);
            if (matches == null || matches.isEmpty()) {
                return false;
            }
            boolean found = false;
            for (FailurePatternMatch match : matches) {
                if (match != null) {
                    found |= addEvidenceSource(out, match.source());
                }
            }
            return found;
        } catch (RuntimeException ex) {
            TraceStore.put("retrieval.order.feedback.sessionEvidenceErrorType", ex.getClass().getSimpleName());
            return false;
        }
    }

    private long feedbackWindowMs() {
        long seconds = 60L;
        NovaFailurePatternProperties props = failurePatternProperties;
        if (props != null && props.getFeedback() != null) {
            var feedback = props.getFeedback();
            seconds = Math.max(seconds, feedback.getCircuitOpenCooldownSeconds());
            seconds = Math.max(seconds, feedback.getNaverTraceTimeoutCooldownSeconds());
            seconds = Math.max(seconds, feedback.getLlmCircuitOpenCooldownSeconds());
            seconds = Math.max(seconds, feedback.getDisambigFallbackCooldownSeconds());
        }
        long clamped = Math.max(1L, Math.min(seconds, 3_600L));
        return clamped * 1_000L;
    }

    private static boolean addEvidenceSource(Set<String> out, Object raw) {
        String source = evidenceSource(raw);
        if (source == null) {
            return false;
        }
        out.add(source);
        return true;
    }

    private static String evidenceSource(Object raw) {
        if (raw == null) {
            return null;
        }
        String value = String.valueOf(raw).trim().toLowerCase(Locale.ROOT);
        if (value.isEmpty() || "unknown".equals(value)) {
            return null;
        }
        if (value.contains("vector") || value.contains("rag")) {
            return "vector";
        }
        if (value.equals("kg") || value.contains("knowledge") || value.contains("graph")) {
            return "kg";
        }
        if (value.contains("web") || value.contains("naver") || value.contains("brave")
                || value.contains("tavily") || value.contains("serpapi") || value.contains("serp_api")) {
            return "web";
        }
        return null;
    }

    private static boolean adjustmentWithinScopedSources(List<?> base, List<?> adjusted, Set<String> scopedSources) {
        List<String> baseCanonical = canonicalPlan(base);
        List<String> adjustedCanonical = canonicalPlan(adjusted);
        for (String label : adjustedCanonical) {
            if (!baseCanonical.contains(label)) {
                return false;
            }
        }
        for (String label : baseCanonical) {
            if (!adjustedCanonical.contains(label) && !scopedSources.contains(label)) {
                return false;
            }
        }
        return unscopedPlan(baseCanonical, scopedSources).equals(unscopedPlan(adjustedCanonical, scopedSources));
    }

    private static List<String> canonicalPlan(List<?> plan) {
        List<String> out = new ArrayList<>(plan == null ? 0 : plan.size());
        if (plan != null) {
            for (Object item : plan) {
                out.add(canonicalSourceOf(item));
            }
        }
        return out;
    }

    private static List<String> unscopedPlan(List<String> plan, Set<String> scopedSources) {
        List<String> out = new ArrayList<>(plan.size());
        for (String label : plan) {
            if (!scopedSources.contains(label)) {
                out.add(label);
            }
        }
        return out;
    }

    private static String canonicalSourceOf(Object o) {
        if (o == null) {
            return "web";
        }
        String s = o.toString();
        if (s == null) {
            return "web";
        }
        String v = s.trim().toLowerCase(Locale.ROOT);

        if (v.contains("web")) {
            return "web";
        }
        if (v.contains("vector") || v.contains("rag")) {
            return "vector";
        }
        if (v.equals("kg") || v.contains("knowledge") || v.contains("graph")) {
            return "kg";
        }
        if (v.contains("disambig")) {
            return "disambig";
        }

        if (v.contains("llm") || v.contains("chat") || v.contains("draft")
                || v.contains("query-transformer") || v.contains("transformer") || v.contains("model")) {
            return "llm";
        }

        return "web";
    }

    private static boolean searchOrRetrievalDisabled(Map<?, ?> metadata) {
        String searchMode = firstString(
                metaValue(metadata, "searchMode", "search.mode", "chat.search.mode"),
                TraceStore.get("chat.uiModeStatus.searchMode"));
        if (isOff(searchMode)) {
            return true;
        }
        String route = stringValue(metaValue(metadata, "rag.dynamic.route"));
        if ("DIRECT_ANSWER".equalsIgnoreCase(route == null ? "" : route.trim())) {
            return true;
        }
        if (truthy(metaValue(metadata,
                "explicitNoAdditionalSearch", "retrieval.explicitNoAdditionalSearch", "noSearch",
                "search.disabled", "retrieval.disabled"))
                || truthy(TraceStore.get("retrieval.explicitNoAdditionalSearch"))) {
            return true;
        }

        Boolean web = firstBoolean(metadata, "allowWeb", "useWebSearch", "retrieval.web.enabled", "web.enabled");
        Boolean rag = firstBoolean(metadata, "allowRag", "useRag", "retrieval.rag.enabled", "rag.enabled");
        if (Boolean.FALSE.equals(web) && Boolean.FALSE.equals(rag)) {
            return true;
        }

        Boolean traceWeb = booleanValue(TraceStore.get("chat.uiModeStatus.useWebSearch"));
        Boolean traceRag = booleanValue(TraceStore.get("chat.uiModeStatus.useRag"));
        return Boolean.FALSE.equals(traceWeb) && Boolean.FALSE.equals(traceRag);
    }

    private static boolean hasFinerScope(Map<?, ?> metadata) {
        return present(metaValue(metadata,
                "requestId", "x-request-id", "traceId", "trace.id", "runId", "runToken",
                "chatRunToken", "chat.run.token"))
                || present(TraceStore.get("requestId"))
                || present(TraceStore.get("trace.id"))
                || present(TraceStore.get("retrievalExecutionId"))
                || present(TraceStore.get("searchExecutionId"))
                || present(safeMdc("x-request-id"))
                || present(safeMdc("traceId"))
                || present(safeMdc("trace"));
    }

    private static Map<?, ?> metadataArgument(Object[] args) {
        if (args == null) {
            return null;
        }
        for (Object arg : args) {
            if (arg instanceof Map<?, ?> map) {
                return map;
            }
        }
        return null;
    }

    private static Object metaValue(Map<?, ?> metadata, String... keys) {
        if (metadata == null || keys == null) {
            return null;
        }
        for (String key : keys) {
            for (Map.Entry<?, ?> entry : metadata.entrySet()) {
                if (key.equals(entry.getKey())) {
                    return entry.getValue();
                }
            }
        }
        return null;
    }

    private static Boolean firstBoolean(Map<?, ?> metadata, String... keys) {
        for (String key : keys) {
            Object value = metaValue(metadata, key);
            Boolean parsed = booleanValue(value);
            if (parsed != null) {
                return parsed;
            }
        }
        return null;
    }

    private static Boolean booleanValue(Object value) {
        if (value instanceof Boolean b) {
            return b;
        }
        if (value == null) {
            return null;
        }
        String text = String.valueOf(value).trim();
        if (text.isEmpty()) {
            return null;
        }
        if ("true".equalsIgnoreCase(text) || "1".equals(text) || "yes".equalsIgnoreCase(text)
                || "on".equalsIgnoreCase(text)) {
            return Boolean.TRUE;
        }
        if ("false".equalsIgnoreCase(text) || "0".equals(text) || "no".equalsIgnoreCase(text)
                || "off".equalsIgnoreCase(text)) {
            return Boolean.FALSE;
        }
        return null;
    }

    private static boolean truthy(Object value) {
        return Boolean.TRUE.equals(booleanValue(value));
    }

    private static boolean isOff(String value) {
        if (value == null) {
            return false;
        }
        String mode = value.trim();
        return "OFF".equalsIgnoreCase(mode) || "NONE".equalsIgnoreCase(mode)
                || "DISABLED".equalsIgnoreCase(mode) || "FALSE".equalsIgnoreCase(mode);
    }

    private static String firstString(Object... values) {
        if (values == null) {
            return null;
        }
        for (Object value : values) {
            String text = stringValue(value);
            if (text != null && !text.isBlank()) {
                return text;
            }
        }
        return null;
    }

    private static String stringValue(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    private static boolean present(Object value) {
        return value != null && !String.valueOf(value).isBlank();
    }

    private static String safeMdc(String key) {
        try {
            return MDC.get(key);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    private static void markBypassed(String reason) {
        TraceStore.put(APPLIED_KEY, Boolean.FALSE);
        TraceStore.put(DISABLED_REASON_KEY, reason);
        TraceStore.put(FOREIGN_BLOCKED_KEY, Boolean.FALSE);
    }

    private record ScopedEvidence(Set<String> sources, String scopeLabel) {
    }
}
