package com.example.lms.service.chat;

import com.example.lms.dto.ChatStreamEvent.PlanStageSnapshot;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.concurrent.ScheduledExecutorService;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

class ChatRunAnswerReceiptFocusedTest {
    @Test
    void cancelledRunCannotBeReplacedBeforeWorkerExit() {
        var scheduler = mock(ScheduledExecutorService.class);
        var registry = new ChatRunRegistry(scheduler);
        registry.replayCapacity = 16;
        var firstRun = registry.beginOrJoin(17L).context();
        var worker = registry.workerLifecycle(firstRun);
        assertTrue(worker.enter());
        try {
            assertTrue(registry.cancelExact(17L, firstRun.clientToken()));
            assertEquals(ChatRunRegistry.Status.CANCELLED,
                    registry.describeExact(17L, firstRun.clientToken()).orElseThrow().status());

            var contender = registry.beginOrJoin(17L);
            assertFalse(contender.owner());
            assertTrue(contender.retryableConflict());
            assertTrue(contender.context().sameRun(firstRun));
            verifyNoInteractions(scheduler);
            assertTrue(registry.beginOrJoin(18L).owner());
        } finally {
            assertTrue(worker.exited());
        }

        var replacement = registry.beginOrJoin(17L);
        assertTrue(replacement.owner());
        assertFalse(replacement.context().sameRun(firstRun));
    }

    @Test
    void cancelledBeforeWorkerEntryDoesNotBlockReplacementOrAdmitLateWorker() {
        var registry = new ChatRunRegistry(mock(ScheduledExecutorService.class));
        registry.replayCapacity = 16;
        var firstRun = registry.beginOrJoin(17L).context();
        var worker = registry.workerLifecycle(firstRun);

        assertTrue(registry.cancelExact(17L, firstRun.clientToken()));
        assertTrue(registry.beginOrJoin(17L).owner());
        assertFalse(worker.enter());
    }

    @Test
    void recoveryAckRejectsReplacedRunEvenIfItsPersistedAnswerIsRetained() {
        var registry = new ChatRunRegistry();
        registry.replayCapacity = 16;
        try {
            var context = registry.beginOrJoin(17L).context();
            assertTrue(context.bindPersistedUserMessage(50L));
            assertTrue(context.markGenerationSucceeded());
            assertTrue(context.tryBeginTranscriptCommit());
            assertTrue(context.markPersisted(51L, List.of()));
            assertTrue(context.claimTerminalEvent("delivery_pending"));
            assertTrue(context.recordFinalEmit("fail_non_serialized", false));
            assertTrue(registry.markDone(context));
            assertTrue(registry.beginOrJoin(17L).owner());
            var old = registry.describeExact(17L, context.clientToken()).orElseThrow();
            assertFalse(old.current());
            assertNull(old.answerReceipt());
            assertFalse(registry.acknowledgeRecoveredDeliveryExact(17L, context.clientToken()));
        } finally {
            registry.shutdown();
        }
    }

    @Test
    void exactPersistedReceiptCannotBeReplacedOrReadThroughAnotherRun() {
        var registry = new ChatRunRegistry();
        registry.replayCapacity = 16;
        try {
            var context = registry.beginOrJoin(17L).context();
            assertTrue(context.bindPersistedUserMessage(50L));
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
            assertEquals(50L, exact.answerReceipt().userMessageId());
            assertEquals(51L, exact.answerReceipt().messageId());
            assertEquals(List.of(stage), exact.answerReceipt().planStages());
            assertTrue(registry.describeExact(18L, context.clientToken()).isEmpty());
        } finally {
            registry.shutdown();
        }
    }
}
