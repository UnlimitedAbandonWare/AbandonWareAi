package com.example.lms.transform;

import static org.junit.jupiter.api.Assertions.assertEquals;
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
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.lang.reflect.Method;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.Timeout;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * API-first lane for QueryTransformer.runLLM (query rewrite): the registered
 * cloud route (LlmRouterAspect.apiAttempt) must answer before the local
 * fastChatModel lane, which stays the last resort.
 */
class QueryTransformerApiFirstLaneTest {

    private static ChatModel stubModel(String text) {
        ChatModel model = mock(ChatModel.class);
        ChatResponse resp = ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
        doReturn(resp).when(model).chat(anyList());
        return model;
    }

    private QueryTransformer newTransformer(ChatModel local, LlmRouterAspect aspect, boolean apiFirst) {
        QueryTransformer transformer = new QueryTransformer(local, Map.of(), null);
        ReflectionTestUtils.setField(transformer, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(transformer, "apiFirstEnabled", apiFirst);
        ReflectionTestUtils.setField(transformer, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(transformer, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(transformer, "apiFirstMaxTokens", 256);
        return transformer;
    }

    private static String runLlm(QueryTransformer transformer, String prompt) throws Exception {
        Method m = QueryTransformer.class.getDeclaredMethod("runLLM", String.class);
        m.setAccessible(true);
        return (String) m.invoke(transformer, prompt);
    }

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    @Timeout(10)
    void apiLaneAnswersBeforeLocal() throws Exception {
        ChatModel local = stubModel("local-rewrite");
        ChatModel api = stubModel("api-rewrite");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        String out = runLlm(newTransformer(local, aspect, true), "rewrite me please");

        assertEquals("api-rewrite", out);
        verify(api).chat(anyList());
        verify(local, never()).chat(anyList());
    }

    @Test
    @Timeout(10)
    void apiLaneRouteUnavailableFallsBackToLocal() throws Exception {
        ChatModel local = stubModel("local-rewrite");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));

        String out = runLlm(newTransformer(local, aspect, true), "rewrite me please");

        assertEquals("local-rewrite", out);
        verify(local).chat(anyList());
    }

    @Test
    @Timeout(10)
    void apiLaneChatFailureFallsBackToLocal() throws Exception {
        ChatModel local = stubModel("local-rewrite");
        ChatModel api = mock(ChatModel.class);
        when(api.chat(anyList())).thenThrow(new RuntimeException("api_chat_failed"));
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        String out = runLlm(newTransformer(local, aspect, true), "rewrite me please");

        assertEquals("local-rewrite", out);
        verify(api).chat(anyList());
        verify(local).chat(anyList());
    }

    @Test
    @Timeout(10)
    void apiLaneBlankOutputFallsBackToLocal() throws Exception {
        ChatModel local = stubModel("local-rewrite");
        ChatModel api = stubModel("");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        String out = runLlm(newTransformer(local, aspect, true), "rewrite me please");

        assertEquals("local-rewrite", out);
        verify(api).chat(anyList());
        verify(local).chat(anyList());
    }

    @Test
    @Timeout(10)
    void apiFirstDisabledKeepsLocalOnly() throws Exception {
        ChatModel local = stubModel("local-rewrite");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);

        String out = runLlm(newTransformer(local, aspect, false), "rewrite me please");

        assertEquals("local-rewrite", out);
        verify(aspect, never()).apiAttempt(anyString(), anyInt(), anyInt());
        verify(local).chat(anyList());
    }

    @Test
    @Timeout(10)
    void apiAndLocalFailureReturnsEmpty() throws Exception {
        ChatModel local = mock(ChatModel.class);
        when(local.chat(anyList())).thenThrow(new RuntimeException("local_down"));
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));

        String out = runLlm(newTransformer(local, aspect, true), "rewrite me please");

        assertEquals("", out);
        verify(local).chat(anyList());
    }
}
