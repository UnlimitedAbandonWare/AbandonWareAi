package com.example.lms.service.rag.fusion;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/** Numeric, request-local provenance for the first three results of one fusion run. */
public record RrfScoreBreakdown(List<Row> rows) {
    public static final int MAX_INPUT_LISTS = 8;
    private static final int MAX_ROWS = 3;

    public record Term(int inputList, int inputRank, double score) {}
    public record Row(int rank, double baseScore, double finalScore, List<Term> terms) {}

    static final class Capture<K> {
        private final Map<K, List<Term>> terms = new HashMap<>();

        void add(K key, int inputList, int inputRank, double term) {
            terms.computeIfAbsent(key, ignored -> new ArrayList<>())
                    .add(new Term(inputList, inputRank, term));
        }

        RrfScoreBreakdown finish(Map<K, Double> scores, List<Map.Entry<K, Double>> ranked) {
            List<Row> rows = new ArrayList<>(MAX_ROWS);
            for (int i = 0; i < Math.min(MAX_ROWS, ranked.size()); i++) {
                var result = ranked.get(i);
                double base = scores.get(result.getKey());
                double adjusted = result.getValue();
                var inputs = terms.get(result.getKey());
                if (!Double.isFinite(base) || !Double.isFinite(adjusted) || inputs == null) {
                    continue;
                }
                rows.add(new Row(i + 1, base, adjusted, List.copyOf(inputs)));
            }
            return new RrfScoreBreakdown(List.copyOf(rows));
        }
    }
}
