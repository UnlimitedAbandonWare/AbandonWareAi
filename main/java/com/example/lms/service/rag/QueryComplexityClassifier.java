package com.example.lms.service.rag;

import java.util.Locale;

public interface QueryComplexityClassifier {
    QueryComplexityGate.Level classify(String query);

    /**
     * Canonical memoization key: trimmed and case-folded so repeat lookups are
     * stable across surrounding whitespace and letter casing.
     */
    static String normalizeKey(String query) {
        return query == null ? "" : query.trim().toLowerCase(Locale.ROOT);
    }
}
