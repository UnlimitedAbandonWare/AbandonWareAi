package com.example.lms.service.rag;

import static org.junit.jupiter.api.Assertions.assertEquals;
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
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * API-first lane for the conditional self-ask aux LLM calls (basicKeywords /
 * followUpKeywords): the registered cloud route must answer first; the local
 * fastChatModel stays the last resort and the heuristic seed/followup fallback
 * stays unchanged.
 */
class SelfAskApiLaneTest {

    private static ChatModel stubModel(String text) {
        ChatModel model = mock(ChatModel.class);
        ChatResponse resp = ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
        doReturn(resp).when(model).chat(anyList());
        return model;
    }

    private SelfAskWebSearchRetriever newRetriever(ChatModel local, LlmRouterAspect aspect, boolean apiFirst) {
        SelfAskWebSearchRetriever r = new SelfAskWebSearchRetriever(null, local, null, null);
        ReflectionTestUtils.setField(r, "llmRouterAspect", aspect);
        ReflectionTestUtils.setField(r, "apiFirstEnabled", apiFirst);
        ReflectionTestUtils.setField(r, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(r, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(r, "apiFirstMaxTokens", 256);
        ReflectionTestUtils.setField(r, "followupsPerLevel", 2);
        return r;
    }

    @SuppressWarnings("unchecked")
    private static List<String> seeds(SelfAskWebSearchRetriever r, String q) {
        return (List<String>) ReflectionTestUtils.invokeMethod(r, "basicKeywords", q, true);
    }

    @SuppressWarnings("unchecked")
    private static List<String> followups(SelfAskWebSearchRetriever r, String parent) {
        return (List<String>) ReflectionTestUtils.invokeMethod(r, "followUpKeywords", parent);
    }

    @Test
    void apiLaneAnswersSeedsBeforeLocal() {
        ChatModel local = stubModel("local-seed");
        ChatModel api = stubModel("api-seed\napi-seed-2");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        List<String> out = seeds(newRetriever(local, aspect, true), "galaxy s26 release date");

        assertEquals(List.of("api-seed", "api-seed-2"), out);
        verify(api).chat(anyList());
        verify(local, never()).chat(anyList());
    }

    @Test
    void apiLaneAnswersFollowupsBeforeLocal() {
        ChatModel local = stubModel("local-followup");
        ChatModel api = stubModel("api-followup");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        List<String> out = followups(newRetriever(local, aspect, true), "galaxy s26");

        assertEquals(List.of("api-followup"), out);
        verify(api).chat(anyList());
        verify(local, never()).chat(anyList());
    }

    @Test
    void apiLaneFailureFallsBackToLocal() {
        ChatModel local = stubModel("local-seed");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt()))
                .thenThrow(new IllegalStateException("api_route_unavailable"));

        List<String> out = seeds(newRetriever(local, aspect, true), "galaxy s26 release date");

        assertEquals(List.of("local-seed"), out);
        verify(local).chat(anyList());
    }

    @Test
    void apiFirstDisabledKeepsLocalOnly() {
        ChatModel local = stubModel("local-seed");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);

        List<String> out = seeds(newRetriever(local, aspect, false), "galaxy s26 release date");

        assertEquals(List.of("local-seed"), out);
        verify(aspect, never()).apiAttempt(anyString(), anyInt(), anyInt());
        verify(local).chat(anyList());
    }

    @Test
    void apiLaneBlankOutputFallsBackToLocal() {
        ChatModel local = stubModel("local-seed");
        ChatModel api = stubModel("");
        LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        when(aspect.apiAttempt(eq("api3"), anyInt(), anyInt())).thenReturn(api);

        List<String> out = seeds(newRetriever(local, aspect, true), "galaxy s26 release date");

        assertEquals(List.of("local-seed"), out);
        verify(api).chat(anyList());
        verify(local).chat(anyList());
    }
}
