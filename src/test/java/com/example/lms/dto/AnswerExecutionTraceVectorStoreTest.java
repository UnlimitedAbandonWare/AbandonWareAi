package com.example.lms.dto;

import com.example.lms.trace.SafeRedactor;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class AnswerExecutionTraceVectorStoreTest {
    private static final String OWNER = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
    private static final String A = "11111111-1111-1111-1111-111111111111";
    private static final String B = "22222222-2222-2222-2222-222222222222";
    private static final String KEY = "vector.store.operations.v1";

    private static Map<String, Object> row(String id, int responses) {
        return Map.of("ownerId", OWNER, "requestIdHash", SafeRedactor.hashValue("fixture"),
                "executionId", id, "outcome", "UNKNOWN", "storeAttempts", 2, "storeResponses", responses);
    }

    private static AnswerExecutionTrace capture(String owner, List<?> rows) {
        var binding = Map.of("ownerId", OWNER, "requestIdHash", SafeRedactor.hashValue("fixture"));
        return AnswerExecutionTrace.capture(Map.of(
                "vector.retrieval.ownerId", owner, "requestId", "fixture",
                "vector.retrieval.bindings.v1", Map.of(A, binding, B, binding),
                "vector.retrieval.executions.v1", rows,
                KEY, List.of(Map.of("attempts", 100, "responses", 99))), null, false, 35);
    }

    @Test
    void persistsDistinctOperationsWithoutIdentifiersOrInferredHits() {
        var t = capture(OWNER, List.of(row(A, 2), row(A, 2), row(B, 1)));
        var expected = List.of(Map.of("attempts", 2, "responses", 2), Map.of("attempts", 2, "responses", 1));
        assertThat(t.facts().get(KEY)).isEqualTo(expected);
        var restored = AnswerExecutionTrace.decode(t.encode());
        assertThat(restored.facts().get(KEY)).isEqualTo(expected);
        assertThat(restored.facts().toString()).doesNotContain(A, B, OWNER, "fixture", "rawMatchCount", "keptCount");
    }

    @Test
    void omitsUnboundAmbiguousOrInjectedOperations() {
        assertThat(capture(B, List.of(row(A, 2))).facts()).doesNotContainKey(KEY);
        assertThat(capture(OWNER, List.of(row(A, 2), row(A, 1))).facts()).doesNotContainKey(KEY);
        assertThat(capture(OWNER, List.of(row(A, 3))).facts()).doesNotContainKey(KEY);
        assertThat(capture(OWNER, List.of()).facts()).doesNotContainKey(KEY);
    }

    @Test
    void storedNumbersAreRevalidatedOnRead() {
        for (Object bad : List.of(-1, 1000001, "2", 2.5, 3)) {
            var t = new AnswerExecutionTrace(Map.of(KEY, List.of(Map.of("attempts", 2, "responses", bad))),
                    List.of(), List.of(), List.of(), List.of());
            var decoded = AnswerExecutionTrace.decode(t.encode());
            assertThat(decoded == null || !decoded.facts().containsKey(KEY)).isTrue();
        }
    }
}
