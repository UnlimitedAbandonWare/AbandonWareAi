package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.service.chat.ChatRunExecutionContext;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class ChatLlmGenerationStepTest {
    @Test
    void allowsPublicationOnlyDuringTheMeasuredGeneration() throws Exception {
        var calls = new ArrayList<String>();
        var run = mock(ChatRunExecutionContext.class);
        when(run.permitFoldStreaming(true)).thenAnswer(invocation -> {
            calls.add("permit");
            return (AutoCloseable) () -> calls.add("restore");
        });

        var result = ChatLlmGenerationStep.generate(run, true, () -> {
            calls.add("generation");
            return "fixture draft";
        }, startedNs -> calls.add("timing"));

        assertEquals("fixture draft", result.draft());
        assertTrue(System.nanoTime() - result.completedNs() >= 0);
        assertEquals(List.of("permit", "generation", "timing", "restore"), calls);
    }

    @Test
    void cancelledGenerationRecordsTimingAndRestoresPermission() {
        var calls = new ArrayList<String>();
        var run = mock(ChatRunExecutionContext.class);
        when(run.permitFoldStreaming(false)).thenAnswer(invocation -> {
            calls.add("deny");
            return (AutoCloseable) () -> calls.add("restore");
        });
        var cancellation = new CancellationException("fixture cancellation");

        assertSame(cancellation, assertThrows(CancellationException.class,
                () -> ChatLlmGenerationStep.generate(run, false, () -> { throw cancellation; },
                        startedNs -> calls.add("timing"))));
        assertEquals(List.of("deny", "timing", "restore"), calls);
    }

    @Test
    void syncWithoutBoundRunStillExecutesModelAndRecordsTiming() throws Exception {
        var calls = new ArrayList<String>();

        var result = ChatLlmGenerationStep.generate(null, false, () -> {
            calls.add("generation");
            return "sync fixture";
        }, startedNs -> calls.add("timing"));

        assertEquals("sync fixture", result.draft());
        assertEquals(List.of("generation", "timing"), calls);
    }

    @Test
    void exhaustedRequestBudgetAbandonsThePermitEvenForABlankDraft() {
        var permit = mock(NightmareBreaker.CallPermit.class);
        ChatLlmGenerationStep.accountFailure(permit, new IllegalStateException("fixture"), true, true);
        verify(permit).completeAbandoned("chat-draft-primary", "request-budget");
        verifyNoMoreInteractions(permit);
    }

    @Test
    void neutralTerminalDoesNotRecordAProviderFailure() {
        var permit = mock(NightmareBreaker.CallPermit.class);
        var failure = new LlmResponseTerminalException("fixture-neutral", LlmFailureClass.CANCELLED_NEUTRAL,
                "", null, "incomplete", null, null);
        ChatLlmGenerationStep.accountTerminal(permit, failure, failure);
        verify(permit).completeAbandoned("chat-draft-primary", "fixture-neutral");
        verifyNoMoreInteractions(permit);
    }

    @Test
    void aPublishedStreamCannotFallBackToASecondAnswer() {
        var request = mock(ChatRequestDto.class);
        var run = mock(ChatRunExecutionContext.class);
        when(run.foldHasPublished()).thenReturn(true);
        assertTrue(ChatLlmGenerationStep.mustPropagateFailure(request, run,
                new IllegalStateException("fixture late failure")));
    }
}
