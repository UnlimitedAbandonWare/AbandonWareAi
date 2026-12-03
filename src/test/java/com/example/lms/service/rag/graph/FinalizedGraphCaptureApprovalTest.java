package com.example.lms.service.rag.graph;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

class FinalizedGraphCaptureApprovalTest {

    private final GeneralGraphScope scope = GeneralGraphScope.indexClaim("a".repeat(64), 7L, 2L);
    private final GraphRagChunkingService chunker = mock(GraphRagChunkingService.class);
    private final BrainStateChatWorkflowAspect capture = new BrainStateChatWorkflowAspect(
            new BrainStateProperties(), chunker, Runnable::run);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void committedApprovalSurvivesTraceCleanup() {
        TraceStore.clear();

        capture.captureFinalized(scope, 13L, 14L, List.of(), true);

        verify(chunker).ingestFinalizedTurn(scope, 13L, 14L);
    }

    @Test
    void staleTraceCannotOverrideTheCommittedDecision() {
        TraceStore.clear();
        TraceStore.put("finalAnswer.memorySaveAllowed", true);

        capture.captureFinalized(scope, 13L, 14L, List.of(), false);

        verifyNoInteractions(chunker);
    }
}
