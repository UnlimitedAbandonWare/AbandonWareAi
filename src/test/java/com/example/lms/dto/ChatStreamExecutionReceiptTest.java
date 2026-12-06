package com.example.lms.dto;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ChatStreamExecutionReceiptTest {
    @Test
    void terminalStreamSerializesTheSamePublicReceiptAsHistory() {
        var mapper = new ObjectMapper();
        var receipt = AnswerExecutionTrace.capture(Map.of("private.request.text", "internal-only"),
                "gpt-6.2-sol", true, 123L);
        var event = ChatStreamEvent.done("gpt-6.2-sol", true, 1L)
                .withObservation(Map.of(AnswerExecutionTrace.KEY, receipt, "private.request.text", "internal-only"))
                .withAnswerPersistence(ChatResponseDto.AnswerPersistence.PERSISTED);

        var serialized = mapper.valueToTree(event);
        assertEquals(mapper.valueToTree(receipt), serialized.path("executionTrace"));
        assertFalse(serialized.toString().contains("internal-only"));
    }
}
