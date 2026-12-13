package com.example.lms.trace;

import com.example.lms.infra.resilience.NightmareKeys;
import com.example.lms.dto.AnswerExecutionTrace;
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
    void finalBreadcrumbPreservesOnlyPublicAnswerClassificationsAcrossRestore() {
        String key = "finalAnswer.outputPath";
        for (String label : java.util.List.of("GROUNDED_FULL", "PARTIAL_GROUNDED_DISTINGUISHED",
                "CONDITIONAL_LOW_CONFIDENCE", "REFERENCE_GENERAL_REASONING",
                "DEGRADED_PROVIDER_FALLBACK", "RESTRICTED_OR_ACTIONABLE_LIMIT")) {
            TraceStore.clear();
            TraceStore.put("llm.client.failed", true);
            TraceStore.put(key, label);
            assertFalse(StageBoundaryBreadcrumbs.recordFromCurrentTrace("final").isEmpty());
            var trace = AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L);
            assertEquals(label, trace.facts().get(key));
            assertEquals(label, AnswerExecutionTrace.decode(trace.encode()).facts().get(key));
        }
    }

    @Test
    void finalBreadcrumbStillRedactsPathsAndRejectsUnrecognizedLabels() {
        for (String invalid : java.util.List.of("docs/internal.txt", "grounded_full", "GROUNDED_FULL/extra")) {
            TraceStore.clear();
            TraceStore.put("llm.client.failed", true);
            TraceStore.put("finalAnswer.outputPath", invalid);
            TraceStore.put("other.outputPath", "GROUNDED_FULL");
            assertFalse(StageBoundaryBreadcrumbs.recordFromCurrentTrace("final").isEmpty());
            assertNotEquals(invalid, TraceStore.get("finalAnswer.outputPath"));
            assertNotEquals("GROUNDED_FULL", TraceStore.get("other.outputPath"));
            assertFalse(AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L)
                    .facts().containsKey("finalAnswer.outputPath"));
        }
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
