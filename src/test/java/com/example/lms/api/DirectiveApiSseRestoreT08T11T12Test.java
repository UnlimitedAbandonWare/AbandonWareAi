package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.dto.LearningContextMetadata;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.orchestration.control.RagControlPresentationBoundary.Projection;
import com.example.lms.service.ChatHistoryService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.slf4j.LoggerFactory;

import java.util.List;
import java.util.Map;

import static com.example.lms.api.ChatApiControllerEvidenceIntegrityTest.result;
import static com.example.lms.api.ChatApiControllerEvidenceIntegrityTest.source;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DirectiveApiSseRestoreT08T11T12Test {
    private static final ObjectMapper JSON = new ObjectMapper();

    @Test
    void t08t09ClaimPassWithZeroPublicBindingsKeepsExplicitEmptyOnWireAndRestore() {
        var candidate = result(List.of(source("W1", "candidate")));
        var result = ChatApiController.freezePublicAnswer(candidate, candidate.content(), false, Projection.failClosed(null));
        var facts = Map.<String, Object>of("finalAnswer.verificationStatus", "pass",
                "finalAnswer.evidenceReleaseState", "metadata_incomplete");
        var receipt = receipt(result.evidence(), facts);
        var terminal = terminal(7L, result.presentation().visibleAnswer(), result.evidence(), receipt);
        assertTrue(JSON.valueToTree(terminal).path("evidence").isArray());
        assertTrue(JSON.valueToTree(terminal).path("evidence").isEmpty());
        assertEquals("pass", terminal.observation().executionTrace().facts().get("finalAnswer.verificationStatus"));
        assertEquals(List.of(), restored(7L, 80L, result.evidence(), receipt).evidence());
    }

    @Test
    void t09t11t12IndependentSessionsRestoreW1ToTheirExactAssistantAndUrl() {
        var alpha = List.of(source("W1", "alpha"));
        var beta = List.of(source("W1", "beta"));
        var alphaTrace = receipt(alpha, Map.of());
        var betaTrace = receipt(beta, Map.of());
        var first = terminal(7L, "First [W1]. Again [W1].", alpha, alphaTrace);
        var second = terminal(9L, "Other [W1].", beta, betaTrace);
        var savedSecond = restored(9L, 90L, second.evidence(), betaTrace);
        var savedFirst = restored(7L, 80L, first.evidence(), alphaTrace);
        assertEquals(80L, savedFirst.assistantMessageId());
        assertEquals(90L, savedSecond.assistantMessageId());
        assertEquals(first.evidence(), savedFirst.evidence());
        assertEquals(second.evidence(), savedSecond.evidence());
        assertEquals(1L, savedFirst.executionTrace().facts().get("finalAnswer.publicEvidenceCount"));
        assertNotEquals(savedFirst.evidence().get(0).source(), savedSecond.evidence().get(0).source());
        assertEquals("https://example.org/alpha",
                JSON.valueToTree(first).path("evidence").get(0).path("source").asText());
    }

    private static AnswerExecutionTrace receipt(List<RagEvidenceMetadata> evidence, Map<String, Object> facts) {
        return ChatApiController.capturePublicAnswerTrace(facts, evidence, false, "fixture", true, 40, null);
    }

    private static ChatStreamEvent terminal(long session, String body, List<RagEvidenceMetadata> evidence,
            AnswerExecutionTrace receipt) {
        return ChatStreamEvent.doneWithAnswer(body, "fixture", true, session, null, null,
                LearningContextMetadata.empty(), evidence, null).withObservation(Map.of(AnswerExecutionTrace.KEY, receipt));
    }

    private static ChatTraceMetaMessageRestorer.SnapshotPointer restored(long session, long assistant,
            List<RagEvidenceMetadata> evidence, AnswerExecutionTrace receipt) {
        var history = mock(ChatHistoryService.class);
        when(history.appendMessageReturningId(eq(session), eq("system"), anyString())).thenReturn(assistant + 1);
        assertEquals(assistant + 1, ChatTraceSnapshotPointerPersister.persist(session, assistant, "fixture", "SSE",
                "/api/chat/stream", Map.of(AnswerExecutionTrace.KEY, receipt), null, null, history,
                LoggerFactory.getLogger(DirectiveApiSseRestoreT08T11T12Test.class), false, evidence));
        var pointer = ArgumentCaptor.forClass(String.class);
        verify(history).appendMessageReturningId(eq(session), eq("system"), pointer.capture());
        return ChatTraceMetaMessageRestorer.parseSnapshotPointer(pointer.getValue(), assistant + 1).orElseThrow();
    }
}
