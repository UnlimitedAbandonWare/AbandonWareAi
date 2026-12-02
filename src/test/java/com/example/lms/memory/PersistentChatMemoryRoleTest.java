package com.example.lms.memory;

import com.example.lms.domain.ChatMessage;
import com.example.lms.repository.ChatMessageRepository;
import com.example.lms.repository.ChatSessionRepository;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.data.message.UserMessage;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class PersistentChatMemoryRoleTest {

    private final ChatMessageRepository msgRepo = mock(ChatMessageRepository.class);
    private final ChatSessionRepository sesRepo = mock(ChatSessionRepository.class);
    private final PersistentChatMemory memory = new PersistentChatMemory("42", msgRepo, sesRepo);

    private static ChatMessage row(String role, String content) {
        return ChatMessage.builder().role(role).content(content).build();
    }

    @Test
    void userRoleMapsToUserMessageCaseInsensitively() {
        when(msgRepo.findBySessionIdOrderByCreatedAtAsc(42L))
                .thenReturn(List.of(row("user", "hello"), row("USER", "hi again")));

        var messages = memory.messages();

        assertEquals(2, messages.size());
        assertTrue(messages.stream().allMatch(UserMessage.class::isInstance));
        assertEquals("hello", ((UserMessage) messages.get(0)).singleText());
        assertEquals("hi again", ((UserMessage) messages.get(1)).singleText());
    }

    @Test
    void assistantAliasesMapToAiMessageCaseInsensitively() {
        when(msgRepo.findBySessionIdOrderByCreatedAtAsc(42L))
                .thenReturn(List.of(
                        row("assistant", "a"),
                        row("ai", "b"),
                        row("model", "c"),
                        row("ASSISTANT", "d")));

        var messages = memory.messages();

        assertEquals(4, messages.size());
        assertTrue(messages.stream().allMatch(AiMessage.class::isInstance));
        assertEquals(List.of("a", "b", "c", "d"),
                messages.stream().map(m -> ((AiMessage) m).text()).toList());
    }

    @Test
    void systemRoleMapsToSystemMessageNotAiMessage() {
        when(msgRepo.findBySessionIdOrderByCreatedAtAsc(42L))
                .thenReturn(List.of(row("system", "ctx"), row("SYSTEM", "ctx2")));

        var messages = memory.messages();

        assertEquals(2, messages.size());
        assertTrue(messages.stream().allMatch(SystemMessage.class::isInstance));
        assertEquals("ctx", ((SystemMessage) messages.get(0)).text());
        assertEquals("ctx2", ((SystemMessage) messages.get(1)).text());
    }

    @Test
    void pathUnrecognizedAndBlankRowsAreSkipped() {
        when(msgRepo.findBySessionIdOrderByCreatedAtAsc(42L))
                .thenReturn(List.of(
                        row("path", "A>B>C"),
                        row("tool", "result"),
                        row(null, "no role"),
                        row("user", "   "),
                        row("assistant", null),
                        row("user", "keep")));

        var messages = memory.messages();

        assertEquals(1, messages.size());
        assertInstanceOf(UserMessage.class, messages.get(0));
        assertEquals("keep", ((UserMessage) messages.get(0)).singleText());
    }
}
