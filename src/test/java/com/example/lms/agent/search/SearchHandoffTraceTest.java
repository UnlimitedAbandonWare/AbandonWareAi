package com.example.lms.agent.search;

import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class SearchHandoffTraceTest {
    @Test void dropsQueryAndKeepsAllowlistOnly() {
        var raw = new LinkedHashMap<String, Object>();
        raw.put("stage", "grok");
        raw.put("reasonCode", "rate_limited");
        raw.put("handoffFrom", "gemini");
        raw.put("handoffTo", "independent");
        raw.put("groundingIsolated", false);
        raw.put("provider", "independent");
        raw.put("query", "synthetic private query");
        Map<String, Object> out = SearchHandoffTrace.allow(raw);
        assertFalse(out.containsKey("query"));
        assertEquals(SearchHandoffTrace.KEYS, List.copyOf(out.keySet()));
        assertEquals("independent", out.get("handoffTo"));
    }
}
