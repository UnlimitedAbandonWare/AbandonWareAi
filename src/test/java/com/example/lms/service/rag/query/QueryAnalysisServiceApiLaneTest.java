package com.example.lms.service.rag.query;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * API-first lane for QueryAnalysisService.analyze: the registered cloud route
 * (LlmRouterAspect.apiAttempt) must answer before the local fastChatModel lane,
 * which stays the last resort.
 */
class QueryAnalysisServiceApiLaneTest {

    private static final String JSON =
            "{\"intent\":\"INFO\",\"entities\":[\"galaxy\"],\"searchQueries\":[\"galaxy\"]}";

    private static ChatModel stubModel(String text) {
        ChatModel model = mock(ChatModel.class);
        ChatResponse resp = ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
        doReturn(resp).when(model).chat(anyList());
        return model;
    }

    private QueryAnalysisService newService(ChatModel local, LlmRouterAspect aspect, boolean apiFirst) {
        QueryAnalysisService service = new QueryAnalysisService();
        ExecutorService executor = Executors.newSingleThreadExecutor();
        ReflectionTestUtils.setField(service, "chatModel", local);
        ReflectionTestUtils.setField(service, "llmFastExecutor", executor);
        ReflectionTestUtils.setField(service, "enabled", true);
        ReflectionTestUtils.setField(service, "timeoutMs", 2500L);
        ReflectionTestUtils.setField(service, "fallbackToExploration", true);
        ReflectionTestUtils.setField(service, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", apiFirst);
        ReflectionTestUtils.setField(service, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(service, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "apiFirstMaxTokens", 512);
        return service;
    }

    @Test
    void apiLaneAnswersBeforeLocal() {
        ChatModel local = stubModel("{\"intent\":\"GENERAL\"}");
        ChatModel api = stubModel(JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        QueryAnalysisResult out = newService(local, aspect, true).analyze("galaxy s26 release date");

        assertEquals(QueryAnalysisResult.QueryIntent.INFO, out.intent());
        verify(api).chat(anyList());
        verify(local, never()).chat(anyList());
    }

    @Test
    void apiLaneFailureFallsBackToLocal() {
        ChatModel local = stubModel(JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));

        QueryAnalysisResult out = newService(local, aspect, true).analyze("galaxy s26 release date");

        assertEquals(QueryAnalysisResult.QueryIntent.INFO, out.intent());
        verify(local).chat(anyList());
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        ChatModel local = stubModel(JSON);
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);

        QueryAnalysisResult out = newService(local, aspect, false).analyze("galaxy s26 release date");

        assertEquals(QueryAnalysisResult.QueryIntent.INFO, out.intent());
        verify(aspect, never()).apiAttempt(org.mockito.ArgumentMatchers.anyString(), anyInt(), anyInt());
        verify(local).chat(anyList());
    }

    @Test
    void apiLaneBlankOutputFallsBackToLocal() {
        ChatModel local = stubModel(JSON);
        ChatModel api = stubModel("");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        QueryAnalysisResult out = newService(local, aspect, true).analyze("galaxy s26 release date");

        assertEquals(QueryAnalysisResult.QueryIntent.INFO, out.intent());
        verify(api).chat(anyList());
        verify(local).chat(anyList());
    }
}