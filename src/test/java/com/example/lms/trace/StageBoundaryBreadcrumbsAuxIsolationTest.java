package com.example.lms.trace;

import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.search.TraceStore;
import com.example.lms.service.llm.LangChain4jLlmClient;
import dev.langchain4j.model.chat.ChatModel;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class StageBoundaryBreadcrumbsAuxIsolationTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void auxDisambiguationReactiveExceptionDoesNotPollutePrimaryLlmBreadcrumb() {
        ChatModel fast = mock(ChatModel.class);
        when(fast.chat(anyList())).thenThrow(new IllegalStateException("TimeoutException on aux disambig"));

        LangChain4jLlmClient client = new LangChain4jLlmClient(fast);
        String out = client.completeWithKey(NightmareKeys.DISAMBIGUATION_CLARIFY, "조화가 좋은 캐릭터는 누구냐?");

        assertEquals("", out);
        assertEquals(true, TraceStore.get("aux.llm.failed"));
        assertEquals("IllegalStateException", TraceStore.get("aux.llm.errorType"));
        assertNull(TraceStore.get("llm.client.failed"));
        assertNull(TraceStore.get("llm.client.errorType"));

        var breadcrumbs = StageBoundaryBreadcrumbs.recordFromCurrentTrace("final");
        assertTrue(breadcrumbs.stream().noneMatch(b -> "llm".equals(b.stage())),
                "aux disambiguation failure must not attribute primary llm failure");
    }

    @Test
    void primaryStageStillRecordsLlmClientFailureWhenNotAux() {
        ChatModel fast = mock(ChatModel.class);
        when(fast.chat(anyList())).thenThrow(new IllegalStateException("primary generation error"));

        LangChain4jLlmClient client = new LangChain4jLlmClient(fast);
        assertEquals("", client.completeWithKey("primary.generation", "hello"));
        assertEquals(true, TraceStore.get("llm.client.failed"));

        var breadcrumbs = StageBoundaryBreadcrumbs.recordFromCurrentTrace("final");
        assertTrue(breadcrumbs.stream().anyMatch(b -> "llm".equals(b.stage()) && "catch".equals(b.failureClass())));
    }
}
