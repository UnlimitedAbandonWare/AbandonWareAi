package com.example.lms.dto;

import com.example.lms.service.chat.ChatRunRegistry;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;

class LiteSearchLifecycleTest {
    private static ChatStreamEvent.ExecutionEventSignal search(String operation, String state) {
        return new ChatStreamEvent.ExecutionEventSignal(
                "STARTED".equals(state) ? "SEARCH_STARTED" : "SEARCH_COMPLETED",
                state, "retrieval:rag", operation, "hash:123456abcdef", 1L, 1L,
                null, null, null, null, null, null);
    }

    @Test
    void compactAndRestoreKeepsRealSearchOutcomeAndOnlyTypedRequestFlags() {
        var events = new ArrayList<Map<String, Object>>();
        events.add(search("hash:abc123abc123", "STARTED").toTraceMap());
        events.add(search("hash:abc123abc123", "PARTIAL").toTraceMap());
        for (int i = 0; i < 90; i++) events.add(Map.of("eventType", "EVIDENCE_FOUND",
                "seq", i + 3, "taskIdHash", "unsafe", "narration", "a".repeat(112)));
        var trace = AnswerExecutionTrace.capture(Map.of("chat.request.useRag", false,
                "chat.request.useWebSearch", "true", "chat.execution.events.v1", events,
                "chat.subsystem.legacyReason", "TIMEOUT_OR_BUDGET"), null, true, 28L);
        assertTrue(java.util.Base64.getUrlDecoder().decode(trace.encode()).length <= 8192);
        var restored = AnswerExecutionTrace.decode(trace.encode());
        assertEquals(false, restored.facts().get("chat.request.useRag"));
        assertFalse(restored.facts().containsKey("chat.request.useWebSearch"));
        assertEquals("TIMEOUT_OR_BUDGET", restored.facts().get("chat.subsystem.legacyReason"));
        var rows = restored.executionEvents();
        assertTrue(rows.stream().noneMatch(row -> "unsafe".equals(row.get("taskIdHash"))));
        assertEquals(92L - rows.size(), restored.facts().get("execution.events.omittedCount"));
        var end = rows.stream().filter(row -> "SEARCH_COMPLETED".equals(row.get("eventType"))).findFirst().orElseThrow();
        assertEquals("PARTIAL", end.get("lifecycleState"));
        assertEquals("hash:123456abcdef", end.get("taskIdHash"));
        assertEquals("hash:abc123abc123", end.get("operationIdHash"));
    }

    @Test
    void legacyStageHashesMayNormalizeOnlyWithinTheCompactByteLimit() throws Exception {
        var inputWithinLimit = legacyStages(37);
        var restored = AnswerExecutionTrace.decode(Base64.getUrlEncoder().withoutPadding().encodeToString(inputWithinLimit));
        assertNotNull(restored);
        assertEquals(20, restored.stages().size());
        assertEquals("hash:012345abcdef", restored.stages().get(0).get("queryHash"));
        assertNotNull(restored.encode());

        var inputOverLimitAfterNormalization = legacyStages(38);
        assertTrue(inputOverLimitAfterNormalization.length <= 8_192);
        assertTrue(inputOverLimitAfterNormalization.length + 20 * "hash:".length() > 8_192);
        assertNull(AnswerExecutionTrace.decode(Base64.getUrlEncoder().withoutPadding()
                .encodeToString(inputOverLimitAfterNormalization)));
    }

    private static byte[] legacyStages(int labelLength) throws Exception {
        var rows = new ArrayList<Map<String, Object>>();
        String label = "x".repeat(labelLength);
        for (int i = 1; i <= 20; i++) {
            rows.add(Map.ofEntries(Map.entry("seq", i), Map.entry("stage", label), Map.entry("step", label),
                    Map.entry("component", label), Map.entry("status", label), Map.entry("failureAction", label),
                    Map.entry("reason", label), Map.entry("durationMs", 999_999), Map.entry("returnedCount", 999_999),
                    Map.entry("queryHash", "012345abcdef"), Map.entry("queryLen", 999_999)));
        }
        return new ObjectMapper().writeValueAsBytes(Map.of("facts", Map.of("serverElapsedMs", 1), "stages", rows));
    }

    @Test
    void cancellationClosesOnlyTheOutstandingOperationOfThisRun() {
        var registry = new ChatRunRegistry();
        try {
            var run = registry.beginOrJoin(301L).context();
            var other = registry.beginOrJoin(302L).context();
            run.reportExecution(search("hash:aaaaaaaaaaaa", "STARTED"));
            run.reportExecution(search("hash:aaaaaaaaaaaa", "COMPLETED"));
            run.reportExecution(search("hash:bbbbbbbbbbbb", "STARTED"));
            other.reportExecution(search("hash:bbbbbbbbbbbb", "STARTED"));
            assertTrue(registry.cancelExact(301L, run.clientToken()));
            run.reportExecution(search("hash:bbbbbbbbbbbb", "COMPLETED"));
            var ended = run.executionEventsTrace().stream()
                    .filter(row -> "SEARCH_COMPLETED".equals(row.get("eventType"))).toList();
            assertEquals(List.of("COMPLETED", "CANCELLED"), ended.stream().map(row -> row.get("lifecycleState")).toList());
            assertEquals("hash:bbbbbbbbbbbb", ended.get(1).get("operationIdHash"));
            assertEquals(run.taskIdHash(), ended.get(1).get("taskIdHash"));
            assertEquals(1, other.executionEventsTrace().size());
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }
}
