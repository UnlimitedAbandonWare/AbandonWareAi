package ai.abandonware.nova.orch.failpattern.aop;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import ai.abandonware.nova.orch.failpattern.FailurePatternCooldownRegistry;
import ai.abandonware.nova.orch.failpattern.FailurePatternDetector;
import ai.abandonware.nova.orch.failpattern.FailurePatternJsonlWriter;
import ai.abandonware.nova.orch.failpattern.FailurePatternMetrics;
import ai.abandonware.nova.orch.failpattern.FailurePatternOrchestrator;
import ai.abandonware.nova.orch.failpattern.PolicyAdjuster;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.aspectj.lang.ProceedingJoinPoint;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class RetrievalOrderFeedbackIsolationTest {

    @AfterEach
    void clearRequestState() {
        TraceStore.clear();
        MDC.clear();
    }

    @Test
    void requestScopedCfvmEvidenceAllowsSameSourceAdjustment() throws Throwable {
        List<Object> base = List.of("WEB", "VECTOR", "KG");
        List<Object> adjusted = List.of("VECTOR", "KG", "WEB");
        PolicyAdjuster adjuster = adjusterReturning(adjusted);
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);
        TraceStore.put("cfvm.detector.source", "web");

        Object result = aspect.aroundDecideOrder(pjp(base, new Object[]{"query", Map.of()}));

        assertEquals(adjusted, result);
        verify(adjuster).adjustOrder(anyList());
        assertEquals(Boolean.TRUE, TraceStore.get("retrieval.order.feedback.applied"));
        assertEquals("request", TraceStore.get("retrieval.order.feedback.scope"));
    }

    @Test
    void unrelatedRequestWithoutScopedEvidenceDoesNotUseGlobalCooldown() throws Throwable {
        List<Object> base = List.of("WEB", "VECTOR", "KG");
        List<Object> adjusted = List.of("VECTOR", "KG", "WEB");
        PolicyAdjuster adjuster = adjusterReturning(adjusted);
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);

        TraceStore.put("cfvm.detector.source", "web");
        assertEquals(adjusted, aspect.aroundDecideOrder(pjp(base, new Object[]{"query", Map.of()})));
        verify(adjuster, times(1)).adjustOrder(anyList());

        TraceStore.clear();
        MDC.put("x-request-id", "request-B");
        Object second = aspect.aroundDecideOrder(pjp(base, new Object[]{"query", Map.of()}));

        assertEquals(base, second);
        verify(adjuster, times(1)).adjustOrder(anyList());
        assertEquals("scope_evidence_missing", TraceStore.get("retrieval.order.feedback.disabledReason"));
    }

    @Test
    void foreignCooldownEffectIsRejectedEvenWhenRequestHasWebEvidence() throws Throwable {
        List<Object> base = List.of("WEB", "VECTOR", "KG");
        List<Object> foreignContaminated = List.of("KG", "VECTOR", "WEB");
        PolicyAdjuster adjuster = adjusterReturning(foreignContaminated);
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);
        TraceStore.put("failpattern.searchRecovery.source", "naver");

        Object result = aspect.aroundDecideOrder(pjp(base, new Object[]{"query", Map.of()}));

        assertEquals(base, result);
        verify(adjuster).adjustOrder(anyList());
        assertEquals(Boolean.FALSE, TraceStore.get("retrieval.order.feedback.applied"));
        assertEquals(Boolean.TRUE, TraceStore.get("retrieval.order.feedback.foreignCooldownBlocked"));
        assertEquals("foreign_cooldown_blocked", TraceStore.get("retrieval.order.feedback.disabledReason"));
    }

    @Test
    void searchModeOffBypassesFeedbackEvenWithScopedEvidence() throws Throwable {
        List<Object> base = List.of("WEB", "VECTOR", "KG");
        PolicyAdjuster adjuster = adjusterReturning(List.of("VECTOR", "KG", "WEB"));
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);
        TraceStore.put("cfvm.detector.source", "web");

        Object result = aspect.aroundDecideOrder(pjp(base, new Object[]{"query", Map.of("searchMode", "OFF")}));

        assertEquals(base, result);
        verifyNoInteractions(adjuster);
        assertEquals("search_disabled", TraceStore.get("retrieval.order.feedback.disabledReason"));
    }

    @Test
    void explicitNoSearchFlagsBypassFeedback() throws Throwable {
        List<Object> base = List.of("WEB", "VECTOR", "KG");
        PolicyAdjuster adjuster = adjusterReturning(List.of("VECTOR", "KG", "WEB"));
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);
        TraceStore.put("cfvm.detector.source", "web");

        Object result = aspect.aroundDecideOrder(pjp(base, new Object[]{"query",
                Map.of("allowWeb", "false", "allowRag", "false")}));

        assertEquals(base, result);
        verifyNoInteractions(adjuster);
        assertEquals("search_disabled", TraceStore.get("retrieval.order.feedback.disabledReason"));
    }

    @Test
    void sessionEvidenceStopsAtFinerRequestRunScope() throws Throwable {
        NovaFailurePatternProperties props = new NovaFailurePatternProperties();
        props.setEnabled(true);
        props.getJsonl().setWriteEnabled(false);
        props.getJsonl().setReadEnabled(false);
        props.getMetrics().setEnabled(false);
        FailurePatternOrchestrator orchestrator = new FailurePatternOrchestrator(
                new FailurePatternDetector(),
                new FailurePatternMetrics(null, props),
                new FailurePatternJsonlWriter(new ObjectMapper(), props),
                new FailurePatternCooldownRegistry(),
                new ObjectMapper(),
                props);

        List<Object> base = List.of("WEB", "VECTOR", "KG");
        List<Object> adjusted = List.of("VECTOR", "KG", "WEB");
        PolicyAdjuster adjuster = adjusterReturning(adjusted);
        RetrievalOrderFeedbackAspect aspect = new RetrievalOrderFeedbackAspect(adjuster);
        ReflectionTestUtils.setField(aspect, "failurePatterns", orchestrator);
        ReflectionTestUtils.setField(aspect, "failurePatternProperties", props);

        MDC.put("sid", "sid-A");
        orchestrator.onLogEvent(System.currentTimeMillis(), "TestLogger", "WARN",
                "[Naver-Trace] Hard Timeout on query");
        TraceStore.clear();

        Object sessionResult = aspect.aroundDecideOrder(pjp(base, new Object[]{"query"}));
        assertEquals(adjusted, sessionResult);
        verify(adjuster, times(1)).adjustOrder(anyList());
        assertEquals("session", TraceStore.get("retrieval.order.feedback.scope"));

        TraceStore.clear();
        MDC.put("x-request-id", "request-inside-sid-A");
        Object requestScopedResult = aspect.aroundDecideOrder(pjp(base, new Object[]{"query"}));

        assertEquals(base, requestScopedResult);
        verify(adjuster, times(1)).adjustOrder(anyList());
        assertEquals("scope_evidence_missing", TraceStore.get("retrieval.order.feedback.disabledReason"));
    }

    private static PolicyAdjuster adjusterReturning(List<Object> adjusted) {
        PolicyAdjuster adjuster = mock(PolicyAdjuster.class);
        when(adjuster.adjustOrder(anyList())).thenAnswer(invocation -> adjusted);
        return adjuster;
    }

    private static ProceedingJoinPoint pjp(Object ret, Object[] args) throws Throwable {
        ProceedingJoinPoint pjp = mock(ProceedingJoinPoint.class);
        when(pjp.proceed()).thenReturn(ret);
        when(pjp.getArgs()).thenReturn(args);
        return pjp;
    }
}
