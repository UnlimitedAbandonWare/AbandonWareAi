package com.example.lms.service.chat;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class GraphCaptureRunLifecycleTest {
    private final ChatRunRegistry registry = new ChatRunRegistry();

    @BeforeEach
    void configureRegistry() {
        registry.replayCapacity = 16;
        registry.ttlSeconds = 60;
    }

    @AfterEach
    void closeRegistry() {
        registry.shutdown();
    }

    @Test
    void committedAttachmentCaptureSurvivesNormalCompletionForTheMatchingAnswer() {
        var run = registry.beginOrJoin(100L).context();
        assertFalse(run.permitsFinalizedAttachmentCapture(200L));
        assertTrue(run.tryBeginTranscriptCommit());
        assertFalse(run.permitsFinalizedAttachmentCapture(200L));
        assertTrue(run.markPersisted(200L, null));
        assertTrue(run.permitsFinalizedAttachmentCapture(200L));
        assertFalse(run.permitsFinalizedAttachmentCapture(201L));

        assertTrue(registry.markDone(run));
        assertTrue(run.isCancellationRequested());
        assertTrue(run.permitsFinalizedAttachmentCapture(200L));
    }

    @Test
    void cancelledAndUnsavedRunsCannotAuthorizeAttachmentCapture() {
        var cancelled = registry.beginOrJoin(100L).context();
        assertTrue(registry.cancelExact(100L, cancelled.runId()));
        assertFalse(cancelled.permitsFinalizedAttachmentCapture(200L));

        var unsaved = registry.beginOrJoin(101L).context();
        assertTrue(registry.markDone(unsaved));
        assertFalse(unsaved.permitsFinalizedAttachmentCapture(200L));
    }

    @Test
    void replacingOrDeletingTheSessionExecutionFencesItsQueuedAttachmentCapture() {
        var replaced = registry.beginOrJoin(100L).context();
        assertTrue(replaced.tryBeginTranscriptCommit());
        assertTrue(replaced.markPersisted(200L, null));
        assertTrue(registry.markDone(replaced));
        registry.beginOrJoin(100L);
        assertFalse(replaced.permitsFinalizedAttachmentCapture(200L));

        var deleted = registry.beginOrJoin(101L).context();
        assertTrue(deleted.tryBeginTranscriptCommit());
        assertTrue(deleted.markPersisted(201L, null));
        assertTrue(registry.markDone(deleted));
        registry.cancelSessionForDeletion(101L);
        assertFalse(deleted.permitsFinalizedAttachmentCapture(201L));
    }
}
