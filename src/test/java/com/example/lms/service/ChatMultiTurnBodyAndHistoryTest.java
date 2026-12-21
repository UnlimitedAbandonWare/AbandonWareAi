package com.example.lms.service;

import com.example.lms.domain.ChatMessage;
import com.example.lms.domain.ChatSession;
import com.example.lms.orchestration.control.RagControlCoordinator;
import com.example.lms.orchestration.control.RagControlPresentationBoundary;
import com.example.lms.orchestration.control.RagControlProjectionRenderer;
import com.example.lms.orchestration.control.RagControlRuntimeAdapter;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.example.lms.search.TraceStore;
import com.example.lms.service.postprocess.OutputSanitizer;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullAndEmptySource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.data.domain.PageRequest;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.List;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class ChatMultiTurnBodyAndHistoryTest {
    @Test
    void quotaCompletionCanReturnConnectionDuringCountWithoutOverbooking() throws Exception {
        var sessions = mock(ChatSessionRepository.class);
        var history = new ChatHistoryServiceImpl(sessions, mock(ChatMessageRepository.class), null, new ObjectMapper(), null);
        var counting = new CountDownLatch(1);
        var allowCount = new CountDownLatch(1);
        when(sessions.countByOwnerKey("owner")).thenReturn(199L).thenAnswer(call -> {
            counting.countDown();
            assertTrue(allowCount.await(5, TimeUnit.SECONDS));
            return 199L; // Snapshot taken before the first creator committed.
        }).thenReturn(200L);
        TransactionSynchronization completion;
        TransactionSynchronizationManager.initSynchronization();
        try {
            history.createEmptyAnonymousSession("first", "owner");
            completion = TransactionSynchronizationManager.getSynchronizations().get(0);
        } finally {
            TransactionSynchronizationManager.clearSynchronization();
        }

        var workers = Executors.newFixedThreadPool(2);
        try {
            var second = workers.submit(() -> assertThrows(ChatHistoryService.SessionQuotaExceededException.class,
                    () -> history.createEmptyAnonymousSession("second", "owner")));
            assertTrue(counting.await(3, TimeUnit.SECONDS));
            var released = workers.submit(() -> completion.afterCompletion(TransactionSynchronization.STATUS_COMMITTED));
            released.get(2, TimeUnit.SECONDS);
            allowCount.countDown();
            second.get(3, TimeUnit.SECONDS);
            assertThrows(ChatHistoryService.SessionQuotaExceededException.class,
                    () -> history.createEmptyAnonymousSession("full", "owner"));
        } finally {
            allowCount.countDown();
            workers.shutdownNow();
            assertTrue(workers.awaitTermination(5, TimeUnit.SECONDS));
        }
    }

    @ParameterizedTest
    @NullAndEmptySource
    @ValueSource(strings = {" \t\n"})
    void missingBodyIsHeldRegardlessOfVerificationResult(String body) {
        for (String status : List.of("unknown", "pass", "corrected")) {
            boolean known = !"unknown".equals(status);
            for (boolean required : List.of(true, false)) {
                var result = ChatWorkflow.applyFinalVerificationReleaseGate(body, required, status, known, known, true);
                assertEquals("HOLD", result.releaseStatus());
                assertEquals("final_answer_blank", result.reasonCode());
                assertFalse(result.releaseAllowed());
                assertFalse(result.knowledgeWriteAllowed());
                assertTrue(result.releasedEvidence().isEmpty());
            }
        }
    }

    @Test
    void historyPaginatesPastSystemMetadataAndMissingAssistantBodies() {
        var repository = mock(ChatMessageRepository.class);
        var history = new ChatHistoryServiceImpl(null, repository, null, null, null);
        String legacy = "The answer body was blank. Please retry the request.";
        when(repository.findNewestWindowBySessionId(42L, PageRequest.of(0, 4))).thenReturn(List.of(
                row(8L, "user", "그 캐릭터의 무기는?"), row(7L, "assistant", OutputSanitizer.MISSING_BODY_NOTICE),
                row(6L, "system", "?MODEL?sol"), row(5L, "assistant", legacy)));
        when(repository.findNewestWindowBySessionId(42L, PageRequest.of(1, 4))).thenReturn(List.of(
                row(4L, "user", legacy), row(3L, "assistant", "이 문구는 오류 안내입니다. " + legacy),
                row(2L, "system", "?MODEL?sol"), row(1L, "user", "캐릭터 소개")));

        var turns = history.getRecentHistoryWindow(42L, 4).orElseThrow();
        assertEquals(List.of(1L, 3L, 4L, 8L), turns.stream().map(ChatHistoryService.RecentHistoryTurn::messageId).toList());
        assertEquals(legacy, turns.get(2).content());
    }

    @Test
    void rollingSummaryKeepsUserHistoryWithoutPromotingEarlierUnapprovedReplies() {
        var messages = mock(ChatMessageRepository.class);
        var sessions = mock(ChatSessionRepository.class);
        var history = new ChatHistoryServiceImpl(sessions, messages, null, new ObjectMapper(), null);
        String prefix = "\u2394RSUM\u2394";
        when(sessions.findById(42L)).thenReturn(Optional.of(new ChatSession("Conversation")));
        when(messages.findTopBySession_IdAndRoleAndContentStartingWithOrderByIdDesc(42L, "system", prefix))
                .thenReturn(Optional.of(row(20L, "system", prefix + "{\"provenanceVersion\":1,\"lastMessageId\":10}\nUser: project Cedar")));
        when(messages.findBySession_IdAndIdGreaterThanOrderByIdAsc(42L, 10L, PageRequest.of(0, 24)))
                .thenReturn(List.of(
                        row(11L, "user", "Use code CEDAR-21"),
                        row(12L, "assistant", "Unverified budget is 900"),
                        row(13L, "user", "Correction: deadline is Friday"),
                        row(14L, "assistant", "Friday is the recorded deadline")));

        try {
            history.updateRollingSummary(42L, 14L);
        } finally {
            TraceStore.clear();
        }

        var saved = ArgumentCaptor.forClass(ChatMessage.class);
        verify(messages).save(saved.capture());
        String snapshot = saved.getValue().getContent();
        assertTrue(snapshot.contains("\"lastMessageId\":14"));
        assertTrue(snapshot.contains("project Cedar"));
        assertTrue(snapshot.contains("Use code CEDAR-21"));
        assertTrue(snapshot.contains("Correction: deadline is Friday"));
        assertTrue(snapshot.contains("Friday is the recorded deadline"));
        assertFalse(snapshot.contains("Unverified budget is 900"));
    }

    @Test
    void legacySummaryWithoutTheApprovalBoundaryIsNotReinjected() {
        var messages = mock(ChatMessageRepository.class);
        var history = new ChatHistoryServiceImpl(null, messages, null, new ObjectMapper(), null);
        String prefix = "\u2394RSUM\u2394";
        when(messages.findTopBySession_IdAndRoleAndContentStartingWithOrderByIdDesc(42L, "system", prefix))
                .thenReturn(Optional.of(row(20L, "system", prefix
                        + "{\"lastMessageId\":10}\nAssistant: fabricated price and deadline")));
        assertTrue(history.getRollingSummary(42L).isEmpty());
    }

    private static ChatMessage row(long id, String role, String content) {
        return ChatMessage.builder().id(id).role(role).content(content).build();
    }

    @Test
    void lastAssistantSkipsMissingBodyAfterRecentUserOnlyTurns() {
        var repository = mock(ChatMessageRepository.class);
        var history = new ChatHistoryServiceImpl(null, repository, null, null, null);
        ChatMessage missing = row(5L, "assistant", OutputSanitizer.MISSING_BODY_NOTICE);
        when(repository.findTopBySessionIdAndRoleOrderByCreatedAtDesc(42L, "assistant"))
                .thenReturn(Optional.of(missing));
        when(repository.findNewestWindowBySessionId(42L, PageRequest.of(0, 24))).thenReturn(List.of(
                row(8L, "user", "Next question"), row(7L, "user", "Earlier attempt"), missing,
                row(4L, "assistant", "An earlier usable answer.")));

        assertEquals(Optional.of("An earlier usable answer."), history.getLastAssistantMessage(42L));
    }

    @Test
    void searchOffStillProjectsAnExplicitMissingBodyHold() {
        var boundary = new RagControlPresentationBoundary(mock(RagControlCoordinator.class),
                new RagControlRuntimeAdapter(), new RagControlProjectionRenderer(), null);
        try {
            RagControlRuntimeAdapter.capturePresentationInput(new RagControlRuntimeAdapter.RuntimeInput(
                    false, 0, 0, false, false, false, true, true, false));
            TraceStore.put("finalAnswer.bodyMissing", true);
            var held = boundary.projectResult("unused", false);
            assertTrue(held.held());
            assertEquals(OutputSanitizer.MISSING_BODY_NOTICE, held.visibleAnswer());
        } finally {
            TraceStore.clear();
        }
        assertFalse(boundary.projectResult("Valid direct answer", false).held());
    }
}
