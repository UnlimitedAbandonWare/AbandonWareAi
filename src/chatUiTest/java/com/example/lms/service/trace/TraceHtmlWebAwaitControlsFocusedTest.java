package com.example.lms.service.trace;

import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Map;
import java.util.HashSet;

import static org.assertj.core.api.Assertions.assertThat;

class TraceHtmlWebAwaitControlsFocusedTest {
    @Test
    void rowClassesPreserveExplicitClassificationAfterDataAttributesAreRemoved() {
        var html = new StringBuilder();
        TraceHtmlWebAwaitEventsRenderer.append(html, Map.of("web.await.events", List.of(
                Map.of("engine", "fixture", "stage", "soft", "cause", "done", "nonOk", true),
                Map.of("engine", "fixture", "stage", "hard", "cause", "done", "timeout", true),
                Map.of("engine", "fixture", "stage", "hard", "cause", "timeout_hard"))), new HashSet<>());

        assertThat(html.toString()).contains("<tr class='trace-await-non-ok' data-ord='1'")
                .contains("<tr class='trace-await-timeout' data-ord='2'")
                .contains("<tr class='trace-await-non-ok trace-await-timeout' data-ord='3'");
    }
}
