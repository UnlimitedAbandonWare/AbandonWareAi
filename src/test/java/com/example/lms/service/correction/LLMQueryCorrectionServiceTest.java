package com.example.lms.service.correction;

import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class LLMQueryCorrectionServiceTest {

    @SuppressWarnings("unchecked")
    private static ObjectProvider<ChatModel> providerOf(ChatModel model) {
        ObjectProvider<ChatModel> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(model);
        return provider;
    }

    @Test
    void sendsCleanKoreanSystemPromptAndPreservesProtectedTerms() {
        ChatModel chatModel = mock(ChatModel.class);
        when(chatModel.chat(any(ChatMessage[].class))).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from("Java 가상 스레드 정리")).build());
        DomainTermDictionary dict = text -> Set.of("Java");
        PromptBuilder promptBuilder = mock(PromptBuilder.class);
        when(promptBuilder.build(any(PromptContext.class))).thenReturn("CORRECTION_PROMPT");

        LLMQueryCorrectionService service =
                new LLMQueryCorrectionService(providerOf(chatModel), dict, promptBuilder);
        ReflectionTestUtils.setField(service, "enabled", true);
        ReflectionTestUtils.setField(service, "maxLength", 140);

        String corrected = service.correct("Java 가산 스레드 정맄");

        assertEquals("Java 가상 스레드 정리", corrected);
        ArgumentCaptor<PromptContext> ctxCaptor = ArgumentCaptor.forClass(PromptContext.class);
        verify(promptBuilder).build(ctxCaptor.capture());
        String sys = ctxCaptor.getValue().systemInstruction();
        assertTrue(sys.contains("너는 한국어 검색어를 교정하는 똑똑한 AI야."));
        assertTrue(sys.contains("다음 '보호어'는 원문 그대로 유지해줘: [Java]"));
        assertFalse(sys.contains("?덈뒗"));
        assertFalse(sys.contains("蹂댄샇"));
    }
}
