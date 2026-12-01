package ai.abandonware.nova.orch.failpattern;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Ensures CFVM weak-feedback failure pattern lookup is isolated per non-blank session ID
 * so cross-session or untagged background failures never leak into another request's reward.
 */
class FailurePatternSessionIsolationTest {

    @AfterEach
    void clearMdc() {
        MDC.clear();
    }

    @Test
    void recentMatchesSinceIsolatesNonBlankSidsAndUntaggedEvents() {
        NovaFailurePatternProperties props = new NovaFailurePatternProperties();
        props.setEnabled(true);
        props.getJsonl().setWriteEnabled(false);
        props.getJsonl().setReadEnabled(false);
        props.getFeedback().setEnabled(false);
        props.getMetrics().setEnabled(false);

        FailurePatternOrchestrator orchestrator = new FailurePatternOrchestrator(
                new FailurePatternDetector(),
                new FailurePatternMetrics(null, props),
                new FailurePatternJsonlWriter(new ObjectMapper(), props),
                new FailurePatternCooldownRegistry(),
                new ObjectMapper(),
                props);

        long start = System.currentTimeMillis() - 10L;

        MDC.put("sid", "sid-A");
        orchestrator.onLogEvent(start + 1L, "TestLogger", "WARN", "[Naver-Trace] Hard Timeout on query A");

        MDC.put("sid", "sid-B");
        orchestrator.onLogEvent(start + 2L, "TestLogger", "WARN", "[Disambig] ambiguous query, falling back");

        MDC.remove("sid");
        orchestrator.onLogEvent(start + 3L, "TestLogger", "WARN", "[NightmareBreaker] OPEN key=WEBSEARCH_BRAVE");

        var matchesA = orchestrator.recentMatchesSince(start, "sid-A");
        assertEquals(1, matchesA.size());
        assertEquals(FailurePatternKind.NAVER_TRACE_TIMEOUT, matchesA.get(0).kind());

        var matchesB = orchestrator.recentMatchesSince(start, "sid-B");
        assertEquals(1, matchesB.size());
        assertEquals(FailurePatternKind.DISAMBIG_FALLBACK, matchesB.get(0).kind());

        var matchesNull = orchestrator.recentMatchesSince(start, null);
        assertEquals(1, matchesNull.size());
        assertEquals(FailurePatternKind.CIRCUIT_OPEN, matchesNull.get(0).kind());

        var matchesBlank = orchestrator.recentMatchesSince(start, "   ");
        assertEquals(1, matchesBlank.size());
        assertEquals(FailurePatternKind.CIRCUIT_OPEN, matchesBlank.get(0).kind());

        assertTrue(orchestrator.recentMatchesSince(start, "sid-C").isEmpty());
    }
}
