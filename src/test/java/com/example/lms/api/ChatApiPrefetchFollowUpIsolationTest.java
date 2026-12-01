package com.example.lms.api;

import com.example.lms.domain.ChatSession;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.ChatWorkflow;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.SettingsService;
import com.example.lms.service.subject.SubjectResolver;
import com.example.lms.web.ClientOwnerKeyResolver;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * Verifies that new bare-entity definition questions (e.g. Turn 2 "헤비가 뭐야?")
 * never inherit an unrelated Turn-1 topic (e.g. "재귀 함수가 뭐야?"), while true
 * attribute/pronoun follow-ups preserve carryover.
 */
class ChatApiPrefetchFollowUpIsolationTest {

    @Test
    void bareEntityTurnTwoDoesNotInheritPriorConceptTopicInPrefetchOrWorkflow() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(101L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "재귀 함수가 뭐야?", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "재귀 함수는 자기 자신을 호출합니다.", 1),
                new ChatHistoryService.RecentHistoryTurn(3L, "user", "헤비가 뭐야?", 2))));

        var subjectResolver = mock(SubjectResolver.class);
        when(subjectResolver.resolveMultipleEntities("재귀 함수가 뭐야?")).thenReturn(List.of("재귀 함수"));
        when(subjectResolver.resolveMultipleEntities("헤비가 뭐야?")).thenReturn(List.of());
        when(subjectResolver.resolve("헤비가 뭐야?", null)).thenReturn(Optional.empty());
        when(subjectResolver.resolveMultipleEntities("Hebi가 뭐야?")).thenReturn(List.of());
        when(subjectResolver.resolveMultipleEntities("스텔라이브가 뭐야?")).thenReturn(List.of());

        var controller = controller(history, subjectResolver);
        var session = session(101L);

        assertNull(controller.resolveTurnPrefetchAnchorSubject(session, "헤비가 뭐야?", false));
        assertNull(controller.resolveTurnPrefetchAnchorSubject(session, "Hebi가 뭐야?", false));
        assertNull(controller.resolveTurnPrefetchAnchorSubject(session, "스텔라이브가 뭐야?", false));

        String carriedWorkflowSubject = ReflectionTestUtils.invokeMethod(
                ChatWorkflow.class,
                "resolveCarriedSessionSubject",
                "User: 재귀 함수가 뭐야?\nAssistant: 자기 자신을 호출하는 함수입니다.",
                "헤비가 뭐야?",
                "GENERAL",
                subjectResolver);
        assertNull(carriedWorkflowSubject);
    }

    @Test
    void trueAttributeAndPronounFollowUpsKeepPriorSubjectCarryover() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(102L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "원신에서 라이덴이 뭐야?", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "라이덴 쇼군은 원신의 캐릭터입니다.", 1))));

        var subjectResolver = mock(SubjectResolver.class);
        when(subjectResolver.resolveMultipleEntities(anyString())).thenReturn(List.of());

        var controller = controller(history, subjectResolver);
        var session = session(102L);

        assertEquals("원신 라이덴", controller.resolveTurnPrefetchAnchorSubject(session, "단점이 뭐야?", false));
        assertEquals("원신 라이덴", controller.resolveTurnPrefetchAnchorSubject(session, "그게 뭐야?", false));
        assertEquals("원신 라이덴", controller.resolveTurnPrefetchAnchorSubject(session, "조화가 좋은 캐릭터는 누구냐?", false));
        assertEquals(true, FollowUpTopicCarryoverHelper.hasExplicitTopicShift("헤비가 뭐야?", "재귀 함수"));
    }

    private static ChatSession session(long id) {
        var session = new ChatSession("prefetch-isolation", "guest-key", "ANON");
        session.setId(id);
        return session;
    }

    private static ChatApiController controller(ChatHistoryService history, SubjectResolver subjectResolver) {
        var settings = mock(SettingsService.class);
        when(settings.getAllSettings()).thenReturn(Map.of());
        var controller = new ChatApiController(history, null, null, settings, null,
                null, null, null, null, null, null, null, null, null, null, null,
                new ObjectMapper(), null, null, mock(ClientOwnerKeyResolver.class));
        ReflectionTestUtils.setField(controller, "subjectResolver", subjectResolver);
        return controller;
    }
}
