package com.example.lms.agent.search;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Allowlist for one handoff trace row. Query text and secrets never enter. */
public final class SearchHandoffTrace {
    public static final List<String> KEYS = List.of(
            "stage", "reasonCode", "handoffFrom", "handoffTo", "groundingIsolated", "provider");

    private SearchHandoffTrace() {}

    public static Map<String, Object> allow(Map<String, Object> raw) {
        var out = new LinkedHashMap<String, Object>();
        if (raw != null) for (String key : KEYS) if (raw.containsKey(key)) out.put(key, raw.get(key));
        return Collections.unmodifiableMap(out);
    }
}
