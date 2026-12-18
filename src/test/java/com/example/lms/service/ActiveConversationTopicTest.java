package com.example.lms.service;

import com.example.lms.domain.ChatMessage;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.service.ChatHistoryService.RecentHistoryTurn;
import com.example.lms.service.ChatHistoryService.UserHistoryWindow;
import com.example.lms.service.chat.ChatRunExecutionContext;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.data.domain.PageRequest;

import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ActiveConversationTopicTest {
    private static final long SESSION = 7;
    private static final long CURRENT = 999;
    private static final String OWNER = "verified-test-owner";

    @Test
    void preservesARequiredFieldInTheMiddleOfTheOpeningOnTurnTwentyOne() {
        var history = mock(ChatHistoryService.class);
        String opening = "Draft the incident handover. " + "Document the handover boundary and checks. ".repeat(10)
                + "Include mandatory validation field DELTA-751 in the final checklist. "
                + "List the support duties and escalation steps. ".repeat(9);
        var messages = new ArrayList<RecentHistoryTurn>();
        messages.add(user(1, opening));
        messages.add(user(2, "Change the answer format to a table."));
        for (long id = 3; id <= 20; id++) messages.add(user(id, "And then?"));
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64))
                .thenReturn(Optional.of(new UserHistoryWindow(messages, true)));

        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, "Tell me more.");

        assertTrue(topic.memory().contains("DELTA-751"));
        assertTrue(topic.memory().contains("Change the answer format to a table."));
        assertTrue(topic.memory().contains("List the support duties and escalation steps."));
    }

    @ParameterizedTest
    @ValueSource(ints = {4, 8, 16, 32, 40})
    void retainsOpeningGoalAndLatestConstraintOutsideRecentWindow(int turns) {
        var repository = mock(ChatMessageRepository.class);
        var history = new ChatHistoryServiceImpl(null, repository, null, null, null);
        var messages = new ArrayList<ChatMessage>();
        for (long id = turns - 1; id >= 1; id--) {
            String content = switch ((int) id) {
                case 1 -> "재난대피훈련 계획의 필수 준비 절차를 설명하고 마지막 줄은 OldEnding으로 작성해 줘.";
                case 2 -> "답변 마지막 줄 문구를 OldEnding에서 NewEnding으로 변경해 줘.";
                default -> "그다음에는?";
            };
            messages.add(ChatMessage.builder().id(id).role("user").content(content).build());
        }
        when(repository.findBySession_IdAndRoleAndIdLessThanOrderByIdDesc(SESSION, "user", CURRENT,
                PageRequest.of(0, 65))).thenReturn(messages);

        String question = "저세히 말해봐.";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        String prompt = render(topic, question, List.of(user(turns - 1, "그다음에는?"),
                new RecentHistoryTurn((long) turns, "assistant", "첫 대피 경로에서 이동 절차를 확인합니다.", 1)));

        assertTrue(prompt.contains("재난대피훈련 계획의 필수 준비 절차"));
        assertTrue(prompt.contains("NewEnding"));
        assertTrue(prompt.contains("첫 대피 경로에서 이동 절차"));
        assertFalse(prompt.contains("OldEnding"));
        assertTrue(topic.memory().length() <= 1250);
    }

    @Test
    void removesOldTopicForResetAndAfterItLeavesTheRecentWindow() {
        var history = mock(ChatHistoryService.class);
        var reset = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false,
                "새로운 주제로 철새를 설명해 줘.");
        assertTrue(reset.resetNow());
        assertTrue(reset.narrow(List.of(user(1, "OldTopic"))).isEmpty());
        verifyNoInteractions(history);

        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(user(1, "OldTopic의 비행 조건을 유지해 줘."),
                        user(20, "새로운 주제로 철새 이동의 원인을 설명해 줘."),
                        user(21, "답변 형식을 표로 변경해 줘."),
                        user(22, "미해결 작업으로 이동 경로 확인도 남겨 줘.")), false)));
        String question = "그러면 그건 어떻게 해?";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        String prompt = render(topic, question,
                List.of(user(18, "OldTopic을 계속해 줘."), user(24, "그다음에는?")));
        assertTrue(prompt.contains("철새 이동의 원인"));
        assertTrue(prompt.contains("표로 변경"));
        assertTrue(prompt.contains("이동 경로 확인"));
        assertFalse(prompt.contains("OldTopic"));
    }

    @Test
    void requiresAnOwnedPersistedTurnAndKeepsUnknownOpeningOut() {
        var history = mock(ChatHistoryService.class);
        var wrongSession = mock(ChatRunExecutionContext.class);
        var noStoredTurn = mock(ChatRunExecutionContext.class);
        when(noStoredTurn.belongsToSession(SESSION)).thenReturn(true);
        String question = "그게 뭐야?";
        assertNull(ActiveConversationTopic.load(history, wrongSession, SESSION, OWNER, true, false, question).memory());
        assertNull(ActiveConversationTopic.load(history, noStoredTurn, SESSION, OWNER, true, false, question).memory());
        assertNull(ActiveConversationTopic.load(history, boundRun(), SESSION, "", true, false, question).memory());
        assertNull(ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, false, false, question).memory());
        assertNull(ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, true, question).memory());
        verifyNoInteractions(history);

        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(
                new UserHistoryWindow(List.of(user(33, "FalseOpening")), false)));
        var partial = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        assertTrue(partial.scopesMemory());
        assertNull(partial.memory());
    }

    @ParameterizedTest
    @ValueSource(strings = {"What is Kafka?", "Design the meeting room booking workflow."})
    void preservesALaterIndependentDefinitionAndSeparatesTheEarlierTopic(String original) {
        var history = mock(ChatHistoryService.class);
        var opener = user(1, original);
        var redis = user(5, "What is Redis?");
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(
                new UserHistoryWindow(List.of(opener, redis, user(8, "And then?")), true)));
        String question = "Tell me more.";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        String prompt = render(topic, question, List.of(opener, redis));
        assertTrue(prompt.contains("What is Redis?"));
        assertFalse(prompt.contains(original));
    }

    @ParameterizedTest
    @ValueSource(strings = {"What is Redis?", "하이젠베르크 불확정성 원리가 뭐야?"})
    void separatesAnIndependentDefinitionOnItsFirstTurn(String question) {
        var history = mock(ChatHistoryService.class);
        var opener = user(1, "What is Rayleigh scattering?");
        var oldAnswer = new RecentHistoryTurn(2L, "assistant", "Rayleigh scattering explains the sky.", 1);
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(opener, user(3, "Tell me more.")), true)));

        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        assertTrue(topic.resetNow());
        assertFalse(render(topic, question, List.of(opener, oldAnswer)).contains("Rayleigh scattering"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"What is TLS?", "Tell me more."})
    void keepsDeclaredRelatedContextOnTheCurrentTurn(String question) {
        var history = mock(ChatHistoryService.class);
        var opener = user(1, "Design a study guide covering TLS and TCP. Keep exactly three bullets.");
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64))
                .thenReturn(Optional.of(new UserHistoryWindow(List.of(opener), true)));

        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        assertFalse(topic.resetNow());
        assertTrue(render(topic, question, List.of(opener)).contains("exactly three bullets"));
    }

    @Test
    void keepsRelatedDefinitionsWithinADeclaredGoal() {
        var history = mock(ChatHistoryService.class);
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(user(1, "Design a study guide covering TLS and TCP. Keep exactly three bullets."),
                        user(2, "What is TLS?"), user(3, "What is TCP?")), true)));
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, "And then?");
        assertTrue(topic.memory().contains("exactly three bullets"));
        assertNull(topic.boundaryId());
    }

    @Test
    void restoresTheEndingFromTheOriginalPressureScenarioAtTurnFour() {
        var history = mock(ChatHistoryService.class);
        String details = "담당자, 확인 시각, 안내 수단과 문제 발생 시의 대응 순서를 함께 넣어 줘. ".repeat(20);
        String opener = ("가상의 회의실 예약 서비스 출시 계획이야. 세 가지 출시 대안을 제안해 줘. " + details)
                .substring(0, 645) + " 이 출시 계획의 모든 답변 마지막 줄에는 솔가지표식만 적어 줘.";
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(user(1, opener), user(3, "자세히 말해 봐."), user(5, "그게 뭐야?")), true)));
        String question = "그러면 다음은?";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        String prompt = render(topic, question, List.of(user(3, "자세히 말해 봐."), user(5, "그게 뭐야?")));
        assertTrue(prompt.contains("세 가지 출시 대안을 제안"));
        assertTrue(prompt.contains("솔가지표식만 적어 줘"));
    }

    @Test
    void retainsTheGoalOfTheSameClauseWhenTheInlineFormatChanges() {
        var history = mock(ChatHistoryService.class);
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(user(1, "Use a table to explain the meeting room booking procedure."),
                        user(2, "Change the format to a bullet list.")), true)));
        String question = "Tell me more.";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        assertTrue(topic.memory().contains("explain the meeting room booking procedure"));
        assertTrue(topic.memory().contains("bullet list"));
        assertFalse(topic.memory().contains("Use a table"));
    }

    @Test
    void retainsTheGoalFollowingAReplacedLanguageInstruction() {
        var history = mock(ChatHistoryService.class);
        when(history.getUserHistoryBefore(SESSION, CURRENT, 64)).thenReturn(Optional.of(new UserHistoryWindow(
                List.of(user(1, "Answer in Korean and explain the meeting room booking procedure. Keep the result concrete."),
                        user(2, "Change the answer language to English.")), true)));
        String question = "Tell me more.";
        var topic = ActiveConversationTopic.load(history, boundRun(), SESSION, OWNER, true, false, question);
        assertTrue(topic.memory().contains("explain the meeting room booking procedure"));
        assertTrue(topic.memory().contains("language to English"));
        assertFalse(topic.memory().contains("Answer in Korean"));
    }

    @Test
    void preservesTheLazyFreshSearchThroughTheNormalServiceAdapter() {
        var workflow = mock(ChatWorkflow.class);
        var service = new ChatService(workflow);
        var calls = new AtomicInteger();
        var request = new ChatRequestDto();
        var prior = ChatWorkflow.priorWebEvidenceSupplier(List.of(), query -> {
            calls.incrementAndGet();
            return List.of("fresh " + query);
        });
        when(workflow.continueChat(same(request), any(java.util.function.Function.class))).thenAnswer(invocation -> {
            var adapted = invocation.<ChatWorkflow.WebEvidenceSupplier>getArgument(1);
            assertTrue(adapted.priorTurnEvidence());
            assertEquals(0, calls.get());
            assertEquals(List.of("fresh scoped"), adapted.freshSearchFallback().apply("scoped"));
            return null;
        });
        service.continueChat(request, prior);
        assertEquals(1, calls.get());
    }

    @ParameterizedTest
    @ValueSource(strings = {"그게 뭐야?", "저세히 말해봐.", "그러면 그건 어떻게 해?",
            "아, 그렇구나. 그럼 적용해 줘.", "아니, 그거 말고.", "그러면 다음은?", "그중에서 두 번째 걸로 해줘."})
    void carriesContextForDescriptionReferenceCorrectionAndAction(String question) {
        assertFalse(FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly(question));
        assertTrue(FollowUpTopicCarryoverHelper.isFollowUpQuery(question), question);
    }

    @Test
    void distinguishesUnderstandingFromARequest() {
        assertTrue(FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly("아, 그렇구나."));
        assertFalse(FollowUpTopicCarryoverHelper.isFollowUpQuery("아, 그렇구나."));
        assertFalse(FollowUpTopicCarryoverHelper.isUnderstandingAcknowledgementOnly("음, 가능할까?"));
    }

    private static String render(ActiveConversationTopic topic, String question, List<RecentHistoryTurn> recent) {
        var context = PromptContext.builder().userQuery(question).memory(topic.memory())
                .topicMemoryScoped(topic.scopesMemory()).recentHistoryTurns(topic.narrow(recent)).build();
        return new StandardPromptBuilder().build(List.of(context.toBuilder().build()), question);
    }

    private static RecentHistoryTurn user(long id, String text) {
        return new RecentHistoryTurn(id, "user", text, 0);
    }

    private static ChatRunExecutionContext boundRun() {
        var run = mock(ChatRunExecutionContext.class);
        when(run.belongsToSession(SESSION)).thenReturn(true);
        when(run.persistedUserMessageId()).thenReturn(CURRENT);
        return run;
    }
}
