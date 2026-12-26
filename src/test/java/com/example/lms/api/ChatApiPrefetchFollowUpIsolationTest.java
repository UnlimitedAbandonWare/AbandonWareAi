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
import static org.junit.jupiter.api.Assertions.assertTrue;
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
    void evidenceOnlyFollowUpUsesImmediateSafeExplanatorySubject() {
        String request = "공식 자료로 확인해 줘.";
        String prior = "물은 왜 100도에서 끓나요? 초등학생도 알 수 있게 설명해 줘.";
        var history = List.of(new ChatHistoryService.RecentHistoryTurn(1L, "user", prior, 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "untrusted assistant text", 1));
        String continued = ChatApiController.continuedWebQuery(history, request);
        assertTrue(continued != null && continued.contains("100도") && continued.contains("공식"));
        assertTrue(!continued.contains("untrusted"));
        assertNull(ChatApiController.continuedWebQuery(history, "다른 주제로 오늘 농구 경기 결과 찾아 줘."));
        for (String blocked : List.of("검색 없이 설명해 줘.", "이 메일을 다듬어 줘: 내일 회의",
                "내 이메일 person@example.org에 관해 설명해 줘.", "그거 말이야")) {
            assertNull(ChatApiController.continuedWebQuery(
                    List.of(new ChatHistoryService.RecentHistoryTurn(3L, "user", blocked, 2)), request));
        }
    }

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

    @Test
    void subjectlessOfficialSearchAfterCondensationUsesOnlyItsOwnSessionTopic() {
        var history = mock(ChatHistoryService.class);
        when(history.getRecentHistoryWindow(eq(103L), anyInt())).thenReturn(Optional.of(List.of(
                new ChatHistoryService.RecentHistoryTurn(1L, "user", "재귀 함수가 뭐야?", 0),
                new ChatHistoryService.RecentHistoryTurn(2L, "assistant", "종료 조건까지 자기 자신을 호출합니다.", 1),
                new ChatHistoryService.RecentHistoryTurn(3L, "user", "한 문장으로 줄여 줘.", 2),
                new ChatHistoryService.RecentHistoryTurn(4L, "assistant", "종료 조건까지 반복합니다.", 3))));
        when(history.getRecentHistoryWindow(eq(104L), anyInt())).thenReturn(Optional.empty());

        var subjectResolver = mock(SubjectResolver.class);
        when(subjectResolver.resolveMultipleEntities(anyString())).thenReturn(List.of());
        when(subjectResolver.resolveMultipleEntities("재귀 함수가 뭐야?")).thenReturn(List.of("재귀 함수"));
        var controller = controller(history, subjectResolver);
        var recent = List.of("User: 재귀 함수가 뭐야?", "Assistant: 종료 조건까지 자기 자신을 호출합니다.",
                "User: 한 문장으로 줄여 줘.", "Assistant: 종료 조건까지 반복합니다.");

        for (String official : List.of("이번에는 공식 문서 근거도 보여 줘.", "이번엔 공식 문서 근거도 보여 줘.")) {
            String anchor = controller.resolveTurnPrefetchAnchorSubject(session(103L), official, false);
            assertEquals("재귀 함수", anchor, official);
            assertEquals("재귀 함수", FollowUpTopicCarryoverHelper.resolveEffectiveCarrySubject(
                    official, null, recent, null), official);
            String providerQuery = ChatApiController.prefetchProviderSearchQuery(
                    official, ChatApiController.anchoredPrefetchQuery(official, anchor));
            assertTrue(providerQuery.contains("재귀 함수"), official);
            assertNull(controller.resolveTurnPrefetchAnchorSubject(session(104L), official, false), official);
        }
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
