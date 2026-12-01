package com.example.lms.plan;

import static com.example.lms.plan.PlanExecutionSpec.TriState.FALSE;
import static com.example.lms.plan.PlanExecutionSpec.TriState.TRUE;
import static com.example.lms.plan.PlanExecutionSpec.TriState.UNKNOWN;
import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import java.util.Map;
import java.util.stream.Stream;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

class PlanExecutionNumericComparisonTest {
    @ParameterizedTest
    @MethodSource("cases")
    void evaluatesTypedPlanOperands(String expression, Object observed, PlanExecutionSpec.TriState expected) {
        PlanExecutionSpec spec = PlanExecutionSpec.parse(Map.of("when", Map.of("any", List.of(expression))));
        String key = expression.substring(0, expression.indexOf(' '));
        Map<String, Object> scope = observed == null ? Map.of() : Map.of(key, observed);
        assertEquals(expected, spec.evaluateWhen(scope).state());
    }

    private static Stream<Arguments> cases() {
        return Stream.of(
                Arguments.of("metrics.items == 3", 3.0, TRUE),
                Arguments.of("metrics.items != 3", 3.0, FALSE),
                Arguments.of("metrics.confidence == 0.90", 0.9, TRUE),
                Arguments.of("metrics.confidence != 0.90", 0.9, FALSE),
                Arguments.of("metrics.items == +0.0", -0.0, TRUE),
                Arguments.of("metrics.items == 2", Double.NaN, UNKNOWN),
                Arguments.of("metrics.items != 2", Double.NaN, UNKNOWN),
                Arguments.of("metrics.items > 2", Double.POSITIVE_INFINITY, UNKNOWN),
                Arguments.of("metrics.items != " + "9".repeat(400), 3, UNKNOWN),
                Arguments.of("metrics.items >= 3", 3.0, TRUE),
                Arguments.of("metrics.items < 2", 3.0, FALSE),
                Arguments.of("metrics.items != 2", 3.0, TRUE),
                Arguments.of("metrics.items == 3", null, UNKNOWN),
                Arguments.of("metrics.items > 3", "unobserved", UNKNOWN),
                Arguments.of("metrics.items == \"3\"", 3.0, FALSE),
                Arguments.of("metrics.items == \"3.0\"", 3.0, TRUE),
                Arguments.of("request.header.mode == \"Brave\"", "brave", TRUE),
                Arguments.of("request.header.mode == 3", "03", FALSE),
                Arguments.of("risk.restricted == true", Boolean.TRUE, TRUE));
    }
}
