package com.example.lms.service.fallback;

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

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class SmartFallbackServiceTest {

    @SuppressWarnings("unchecked")
    private static ObjectProvider<ChatModel> providerOf(ChatModel model) {
        ObjectProvider<ChatModel> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(model);
        return provider;
    }

    @Test
    void triggersWhenVerifiedSaysNoInfoInKoreanAndUsesCleanPrompt() {
        ChatModel chatModel = mock(ChatModel.class);
        when(chatModel.chat(any(ChatMessage[].class))).thenReturn(
                ChatResponse.builder().aiMessage(AiMessage.from("안내 응답")).build());
        PromptBuilder promptBuilder = mock(PromptBuilder.class);
        when(promptBuilder.build(any(PromptContext.class))).thenReturn("BUILT_PROMPT");

        SmartFallbackService service = new SmartFallbackService(
                providerOf(chatModel), null, null, null, promptBuilder);
        ReflectionTestUtils.setField(service, "enabled", true);

        FallbackResult result = service.maybeSuggestDetailed(
                "원신에서 에스코피에가 누구야?",
                "기존 컨텍스트 존재",
                "정보 없음");

        assertTrue(result.isFallback());
        assertNotNull(result.suggestion());
        assertTrue(result.suggestion().contains("안내 응답"));
        ArgumentCaptor<PromptContext> ctxCaptor = ArgumentCaptor.forClass(PromptContext.class);
        verify(promptBuilder).build(ctxCaptor.capture());
        PromptContext captured = ctxCaptor.getValue();
        assertTrue(captured.systemInstruction().contains("한국어 어시스턴트다"));
        assertTrue(captured.userQuery().contains("[게임/도메인] 원신"));
        assertFalse(captured.systemInstruction().contains("?類"));
        assertFalse(captured.userQuery().contains("?癒"));
    }

    @Test
    void templateFallbackWhenModelAbsentUsesCleanKoreanAndHashedQuery() {
        SmartFallbackService service = new SmartFallbackService(
                providerOf(null), null, null, null, mock(PromptBuilder.class));
        ReflectionTestUtils.setField(service, "enabled", true);

        String suggestion = service.maybeSuggest("원신에서 에스코피에가 누구야?", "", null);

        assertNotNull(suggestion);
        assertTrue(suggestion.contains("queryHash12="));
        assertTrue(suggestion.contains("정확한 이름이나 의도를 알려주시면 다시 찾아볼게요."));
        assertFalse(suggestion.contains("揶쎛"));
    }
}
