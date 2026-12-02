package com.example.lms.service.chat;

import com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class ChatRunAnswerReceiptFocusedTest {
    @Test
    void exactPersistedReceiptCannotBeReplacedOrReadThroughAnotherRun() {
        var registry = new ChatRunRegistry();
        registry.replayCapacity = 16;
        try {
            var context = registry.beginOrJoin(17L).context();
            var stage = new PlanStageSnapshot("analyze.selfAsk", "executed", 0, 23L, "marker");
            assertFalse(context.markPersisted(51L, List.of(stage)));
            assertNull(registry.describeExact(17L, context.clientToken()).orElseThrow().answerReceipt());
            assertTrue(context.markGenerationSucceeded());
            assertTrue(context.tryBeginTranscriptCommit());
            assertTrue(context.markPersisted(51L, List.of(stage)));
            assertFalse(context.markPersisted(52L, List.of()));
            var exact = registry.describeExact(17L, context.clientToken()).orElseThrow();
            assertTrue(exact.outcome().persisted());
            assertEquals(1, exact.outcome().persistenceCount());
            assertEquals(51L, exact.answerReceipt().messageId());
            assertEquals(List.of(stage), exact.answerReceipt().planStages());
            assertTrue(registry.describeExact(18L, context.clientToken()).isEmpty());
        } finally {
            registry.shutdown();
        }
    }
}
