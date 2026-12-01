package com.example.lms.search;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import com.example.lms.prompt.QueryKeywordPromptBuilder;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * API-first lane for KeywordSelectionService.select: the registered cloud route
 * (LlmRouterAspect.apiAttempt) must answer before the local fastChatModel lane,
 * which stays the last resort; existing heuristic fallback stays unchanged.
 */
class KeywordSelectionServiceApiLaneTest {

    private static final String API_JSON = "{\"must\":[\"galaxy s26\"],\"should\":[\"release\"]}";
    private static final String LOCAL_JSON = "{\"must\":[\"local-kw\"]}";

    private static ChatModel stubModel(String text) {
        ChatModel model = mock(ChatModel.class);
        ChatResponse resp = ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
        doReturn(resp).when(model).chat(anyList());
        return model;
    }

    private KeywordSelectionService newService(ChatModel local, LlmRouterAspect aspect, boolean apiFirst) {
        KeywordSelectionService service = new KeywordSelectionService(local, new QueryKeywordPromptBuilder());
        ReflectionTestUtils.setField(service, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", apiFirst);
        ReflectionTestUtils.setField(service, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(service, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "apiFirstMaxTokens", 512);
        return service;
    }

    @Test
    void apiLaneAnswersBeforeLocal() {
        ChatModel local = stubModel(LOCAL_JSON);
        ChatModel api = stubModel(API_JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        Optional<com.example.lms.search.terms.SelectedTerms> out =
                newService(local, aspect, true).select("galaxy s26 release date", "general", 3);

        assertTrue(out.isPresent());
        assertTrue(out.get().getMust().contains("galaxy s26"));
        verify(api).chat(anyList());
        verify(local, never()).chat(anyList());
    }

    @Test
    void apiLaneFailureFallsBackToLocal() {
        ChatModel local = stubModel(LOCAL_JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));

        Optional<com.example.lms.search.terms.SelectedTerms> out =
                newService(local, aspect, true).select("galaxy s26 release date", "general", 3);

        assertTrue(out.isPresent());
        assertTrue(out.get().getMust().contains("local-kw"));
        verify(local).chat(anyList());
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        ChatModel local = stubModel(LOCAL_JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);

        Optional<com.example.lms.search.terms.SelectedTerms> out =
                newService(local, aspect, false).select("galaxy s26 release date", "general", 3);

        assertTrue(out.isPresent());
        verify(aspect, never()).apiAttempt(anyString(), anyInt(), anyInt());
        verify(local).chat(anyList());
    }

    @Test
    void apiLaneBlankOutputFallsBackToLocal() {
        ChatModel local = stubModel(LOCAL_JSON);
        ChatModel api = stubModel("");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        Optional<com.example.lms.search.terms.SelectedTerms> out =
                newService(local, aspect, true).select("galaxy s26 release date", "general", 3);

        assertTrue(out.isPresent());
        assertTrue(out.get().getMust().contains("local-kw"));
        verify(api).chat(anyList());
        verify(local).chat(anyList());
    }
}
