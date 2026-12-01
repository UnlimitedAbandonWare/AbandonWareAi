package com.example.lms.api;

import com.example.lms.dto.GenerationObservation;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.model.chat.response.ChatResponseMetadata;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * modelUsed honesty: when the LLM result reports no model (or only a
 * LangChain wrapper label), the label must come from the gateway-observed
 * serving model before falling back to the requested/configured name. A
 * non-held answer must not advertise a model that never produced it; when
 * nothing was observed the previous requested->configured fallback stays.
 */
class ChatModelMetaObservedModelTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static ChatResponse response(String modelName) {
        return ChatResponse.builder()
                .aiMessage(AiMessage.from("ok"))
                .metadata(ChatResponseMetadata.builder().modelName(modelName).build())
                .build();
    }

    @Test
    void llmSilentUsesObservedServingModelOverRequested() {
        GenerationObservation.capture(response("fallback-model-1"), null, "api3", 1, null).store();
        assertEquals("fallback-model-1",
                ChatModelMetaSupport.resolveModelUsed(null, "req-model", "def-model"),
                "a fallback that actually served must not be hidden behind the requested name");
    }

    @Test
    void wrapperLabelFallsBackToObservedBeforeRequested() {
        GenerationObservation.capture(response("real-served-1"), null, null, 0, null).store();
        assertEquals("real-served-1",
                ChatModelMetaSupport.resolveModelUsed("lc:SomeChatModel", "req-model", "def-model"));
    }

    @Test
    void wrapperSuffixSurvivesObservedBase() {
        GenerationObservation.capture(response("real-served-1"), null, null, 0, null).store();
        assertEquals("real-served-1:fallback:evidence",
                ChatModelMetaSupport.resolveModelUsed("lc:SomeChatModel:fallback:evidence",
                        "req-model", "def-model"));
    }

    @Test
    void concreteLlmModelStillWinsOverObservation() {
        GenerationObservation.capture(response("obs-other"), null, null, 0, null).store();
        assertEquals("llm-model",
                ChatModelMetaSupport.resolveModelUsed("llm-model", "req-model", "def-model"));
    }

    @Test
    void noObservationKeepsRequestedThenConfiguredFallback() {
        TraceStore.clear();
        assertEquals("req-model",
                ChatModelMetaSupport.resolveModelUsed(null, "req-model", "def-model"));
        assertEquals("def-model",
                ChatModelMetaSupport.resolveModelUsed(null, "  ", "def-model"));
        assertEquals("req-model:fallback:evidence",
                ChatModelMetaSupport.resolveModelUsed("lc:SomeChatModel:fallback:evidence",
                        "req-model", "def-model"));
    }
}
