package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.ensemble.PreparedContextPacket;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.util.TokenCounter;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.data.message.UserMessage;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

class ChatPromptMessageStepTest {
    private static final PromptBuilder BUILDER = (contexts, question) -> "rendered evidence";

    @AfterEach
    void clearScope() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void ordersPolicyBeforeEvidenceThenHistoryPreferencesAndCurrentQuestion() {
        var guard = GuardContext.defaultContext();
        guard.setSensitiveTopic(true);
        GuardContextHolder.set(guard);
        var context = PromptContext.builder().userQuery("original question")
                .responsePreferences(Map.of("responseTone", "brief")).build();
        var previous = AiMessage.from("previous answer");
        var current = UserMessage.from("original question");
        var result = ChatPromptMessageStep.assemble(
                new ChatPromptMessageStep.Input(context, null, "instructions", "rendered evidence",
                        "output policy", () -> List.of(previous), null, () -> current), BUILDER, null, "[PRIVACY_BOUNDARY]");

        assertSame(guard, result.guardContext());
        assertEquals(0, result.instructionIndex());
        assertEquals(3, result.contextIndex());
        var messages = result.messages();
        assertEquals("instructions", assertInstanceOf(SystemMessage.class, messages.get(0)).text());
        assertEquals("output policy", assertInstanceOf(SystemMessage.class, messages.get(1)).text());
        assertTrue(assertInstanceOf(SystemMessage.class, messages.get(2)).text().contains("[PRIVACY_BOUNDARY]"));
        assertEquals("rendered evidence", assertInstanceOf(SystemMessage.class, messages.get(3)).text());
        assertSame(previous, messages.get(4));
        assertTrue(assertInstanceOf(UserMessage.class, messages.get(5)).singleText().contains("responseTone: brief"));
        assertSame(current, messages.get(6));
    }

    @Test
    void preparedContextUsesUserAuthorityAndDoesNotInventAnInstructionSlot() {
        var context = PromptContext.builder().userQuery("original question")
                .preparedContextPacket(mock(PreparedContextPacket.class)).build();
        var current = UserMessage.from("original question");
        var result = ChatPromptMessageStep.assemble(
                new ChatPromptMessageStep.Input(context, null, "", "prepared evidence",
                        "", List::of, null, () -> current), BUILDER, null, "[PRIVACY_BOUNDARY]");
        assertEquals(-1, result.instructionIndex());
        assertEquals(0, result.contextIndex());
        assertEquals("prepared evidence", assertInstanceOf(UserMessage.class, result.messages().get(0)).singleText());
        assertSame(current, result.messages().get(1));
    }

    @Test
    void briefAndExplicitPolishReachTheInitialUserPreferences() {
        var request = ChatRequestDto.builder().responseLength("brief").polish(true).build();
        var question = UserMessage.from("original question");
        var context = PromptContext.builder().userQuery(question.singleText())
                .responsePreferences(responsePreferences(request)).build();
        var result = ChatPromptMessageStep.assemble(
                new ChatPromptMessageStep.Input(context, null, "", "rendered evidence",
                        "", List::of, null, () -> question), BUILDER, null, "[PRIVACY_BOUNDARY]");
        var messages = result.messages();
        String preferences = assertInstanceOf(UserMessage.class, messages.get(messages.size() - 2)).singleText();
        assertTrue(preferences.contains("responseLength: brief"));
        assertTrue(preferences.contains("Polish wording in the brief response"));
        assertTrue(preferences.contains("Preserve citations"));
        assertSame(question, messages.get(messages.size() - 1));
        assertFalse(responsePreferences(request.toBuilder().polish(false).build()).containsKey("briefPolish"));
        assertFalse(responsePreferences(request.toBuilder().responseLength("standard").build()).containsKey("briefPolish"));
    }

    private static Map<String, String> responsePreferences(ChatRequestDto request) {
        return org.springframework.test.util.ReflectionTestUtils.invokeMethod(ChatWorkflow.class, "responsePreferences", request);
    }

    @Test
    void budgetFitKeepsTheRecentRolePairAndCitationOnce() {
        var expired = new ChatConversationContext.Turn("old question ".repeat(24), "old answer ".repeat(24));
        var retained = new ChatConversationContext.Turn("최근 질문", "최근 답변");
        var conversation = new ChatConversationContext(List.of(expired, retained), "", List.of());
        var prompt = PromptContext.builder().userQuery("current question")
                .history(retained.question()).lastAssistantAnswer(retained.answer()).build();
        PromptBuilder renderer = (contexts, question) -> {
            var context = contexts.get(0);
            return "[W1] grounded evidence\n" + Objects.toString(context.history(), "")
                    + Objects.toString(context.lastAssistantAnswer(), "");
        };
        var messages = new ArrayList<ChatMessage>();
        messages.add(SystemMessage.from(renderer.build(prompt)));
        messages.addAll(conversation.roleMessages());
        var current = UserMessage.from("current question");
        messages.add(current);

        var fitted = conversation.fit(messages, 0, prompt, renderer, 500, 100);

        assertEquals(4, fitted.size());
        assertEquals("[W1] grounded evidence\n", assertInstanceOf(SystemMessage.class, fitted.get(0)).text());
        assertEquals(retained.question(), assertInstanceOf(UserMessage.class, fitted.get(1)).singleText());
        assertEquals(retained.answer(), assertInstanceOf(AiMessage.class, fitted.get(2)).text());
        assertSame(current, fitted.get(3));
        assertTrue(TokenCounter.estimateTextChatInput(fitted) < TokenCounter.estimateTextChatInput(messages));
        assertFalse(fitted.toString().contains("old answer"));
    }
}
