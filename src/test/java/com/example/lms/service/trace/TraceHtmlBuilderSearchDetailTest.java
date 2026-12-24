package com.example.lms.service.trace;

import com.example.lms.service.NaverSearchService.SearchStep;
import com.example.lms.service.NaverSearchService.SearchTrace;
import com.example.lms.trace.SafeRedactor;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TraceHtmlBuilderSearchDetailTest {
    private final TraceHtmlBuilder builder = new TraceHtmlBuilder(null);

    @Test
    void maskedQueryPreservesObservedIdentityWithoutHashingThePlaceholder() {
        var trace = new SearchTrace();
        trace.provider = "hybrid:BOUNDED";
        trace.query = "[redacted]";
        trace.queryHash = "hash:0123456789ab";
        trace.queryLength = 23;
        trace.steps.add(new SearchStep("hash:abcdeffedcba", 3, 2, 45));
        trace.steps.add(new SearchStep("[redacted]", 0, 0, 46));

        String html = render(trace, Map.of("dbg.search.enabled", true));

        assertTrue(html.contains("Search Trace - query: hash:0123456789ab"));
        assertTrue(html.contains("len=23"));
        assertTrue(html.contains("data-query='hash:abcdeffedcba'"));
        assertTrue(html.contains("질의 비공개"));
        assertFalse(html.contains(SafeRedactor.hash12("[redacted]")));
        assertFalse(html.contains("data-qlen='10'"));
    }

    @Test
    void invalidIdentityCannotSubstituteAnEffectiveQueryOrAnotherStepsIdentity() {
        var trace = new SearchTrace();
        trace.provider = "hybrid:BOUNDED";
        trace.query = "[redacted]";
        trace.queryHash = "hash:malformed";
        trace.queryLength = 10;
        trace.steps.add(new SearchStep("PROVIDER:brave:timeout", 0, 0, 56));

        String html = render(trace, Map.of("dbg.search.enabled", true,
                "web.effectiveQuery", "a different synthetic query"));

        assertTrue(html.contains("Search Trace - query: 질의 비공개"));
        assertFalse(html.contains("hash:malformed"));
        assertFalse(html.contains("a different synthetic query"));
        assertFalse(html.contains(SafeRedactor.hash12("PROVIDER:brave:timeout")));
    }

    @Test
    void orchestrationModeRequiresAnObservedMode() {
        String unobserved = render(null, Map.of("orch.webRateLimited", true));
        String observed = render(null, Map.of("orch.mode", "NORMAL", "orch.webRateLimited", true));
        String unsupported = render(null, Map.of("orch.mode", "NIGHTMARE", "orch.webRateLimited", true));

        assertTrue(unobserved.contains("<b>Mode</b>: 미관측"));
        assertTrue(observed.contains("<b>Mode</b>: NORMAL"));
        assertTrue(unsupported.contains("<b>Mode</b>: 미관측"));
        assertFalse(unsupported.contains("<b>Mode</b>: NIGHTMARE"));
    }

    @Test
    void metadataPressureRetainsTheRecordedMode() {
        Map<String, Object> crowded = new LinkedHashMap<>();
        for (int i = 0; i < 801; i++) crowded.put("synthetic.misc." + i, i);
        crowded.put("orch.mode", "BYPASS");

        String html = render(null, crowded);

        assertTrue(html.contains("<b>Mode</b>: BYPASS"));
    }

    @Test
    void nightmareBreakerShowsOnlyObservedProviderStatesApartFromTheMode() {
        List<Map<String, Object>> events = List.of(
                Map.of("engine", "Brave", "phase", "start", "tNs", 100L, "breaker", "closed"),
                Map.of("engine", "Brave", "phase", "end", "tNs", 300L, "breaker", "open(remMs=12)"),
                Map.of("engine", "Brave", "phase", "end", "tNs", 200L, "breaker", "closed"),
                Map.of("engine", "Naver", "phase", "end", "tNs", 400L, "breaker", "closed"),
                Map.of("engine", "Naver", "phase", "end", "tNs", 500L, "breaker", "invalid"),
                Map.of("engine", "other-provider", "phase", "end", "tNs", 600L, "breaker", "closed"));
        String html = render(null, Map.of("orch.mode", "NORMAL", "web.provider.events", events));
        String unobserved = render(null, Map.of("nightmare.breaker.open", true));

        assertTrue(html.contains("<strong>NIGHTMARE breaker</strong>"));
        assertTrue(html.contains("Brave ON (OPEN/HALF_OPEN)"));
        assertTrue(html.contains("Naver OFF (CLOSED)"));
        assertTrue(html.contains("<b>Mode</b>: NORMAL"));
        assertFalse(html.contains("other-provider OFF"));
        assertFalse(unobserved.contains("<strong>NIGHTMARE breaker</strong>"));
    }

    private String render(SearchTrace trace, Map<String, Object> context) {
        return builder.buildSplitPanelWithMetadata(trace, List.of(), List.of(), null, context, true).html();
    }
}
