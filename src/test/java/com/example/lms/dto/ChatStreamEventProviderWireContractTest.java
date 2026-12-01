package com.example.lms.dto;

import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

/**
 * Wire contract for scripts/test_model_policy.py model_policy_step: the
 * terminal SSE event on /api/chat/stream must expose providerUsed (and
 * modelUsed) at top level so provider evidence does not need an operator flag.
 * providerUsed is the observed provider only; requested/configured identity
 * never fills it (see ChatResponseDtoObservationContractTest).
 */
class ChatStreamEventProviderWireContractTest {
    private static final ObjectMapper MAPPER = new ObjectMapper();
    @AfterEach void cleanup() { TraceStore.clear(); }

    @Test void doneEventCarriesProviderUsedAndModelUsedAtTopLevel() {
        Map<String, Object> trace = Map.of(
                "observedProvider", "groq",
                "observedModel", "openai/gpt-oss-120b",
                "routeId", "primary");
        JsonNode json = MAPPER.valueToTree(ChatStreamEvent
                .done("openai/gpt-oss-120b", false, 1L, "FACT", 2L,
                        LearningContextMetadata.empty(), List.of(), null)
                .withObservation(trace));
        assertEquals("final", json.path("type").asText());
        assertEquals("openai/gpt-oss-120b", json.path("modelUsed").asText(null), "modelUsed");
        assertEquals("groq", json.path("providerUsed").asText(null), "providerUsed");
        assertEquals("groq", json.path("observedProvider").asText(null), "observedProvider stays");
    }

    @Test void terminalEventCarriesProviderUsed() {
        Map.of("observedProvider", "groq", "observedModel", "openai/gpt-oss-120b")
                .forEach(TraceStore::put);
        ChatResponseDto dto = new ChatResponseDto("synthetic", 1L, "openai/gpt-oss-120b", false);
        JsonNode json = MAPPER.valueToTree(ChatStreamEvent.terminal(dto));
        assertEquals("final", json.path("type").asText());
        assertEquals("groq", json.path("providerUsed").asText(null), "providerUsed");
        assertEquals("openai/gpt-oss-120b", json.path("modelUsed").asText(null), "modelUsed");
    }

    @Test void providerUsedOmittedWhenProviderNotObserved() {
        JsonNode json = MAPPER.valueToTree(ChatStreamEvent.done("m", false, 1L)
                .withObservation(Map.of("observedModel", "m-observed")));
        assertFalse(json.has("providerUsed"), "providerUsed must be absent when unknown");
    }

    @Test void requestedOrSelectedIdentityNeverBecomesProviderUsed() {
        JsonNode json = MAPPER.valueToTree(ChatStreamEvent.done("requested-model", false, 1L)
                .withObservation(Map.of("selectedModel", "sel-M", "modelUsed", "claimed-M")));
        assertFalse(json.has("providerUsed"), "no observedProvider -> no providerUsed");
    }
}
