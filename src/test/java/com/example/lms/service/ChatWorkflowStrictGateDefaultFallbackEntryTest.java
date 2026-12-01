package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.llm.ModelSelectionException;
import com.example.lms.service.ChatModelCatalogService.Choice;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.Test;

/**
 * sync503 entry-path RED->GREEN: drives the real {@code continueChat} entry to
 * the strict-model gate (ChatWorkflow:1458). A strict selection whose model was
 * defaulted from saved settings (no explicit request model) must fall back to
 * the first servable api-first policy route instead of throwing
 * {@code ModelSelectionException("model_unavailable")} -> HTTP 503.
 * Explicit strict selections keep throwing (behaviour unchanged).
 */
class ChatWorkflowStrictGateDefaultFallbackEntryTest {

    private static ChatWorkflow newWorkflow(ChatModelCatalogService catalog) throws Exception {
        ChatWorkflow wf = new org.springframework.objenesis.SpringObjenesis()
                .newInstance(ChatWorkflow.class);
        var field = ChatWorkflow.class.getDeclaredField("chatModelCatalogService");
        field.setAccessible(true);
        field.set(wf, catalog);
        return wf;
    }

    private static ChatModelCatalogService catalogMissing(String modelId, String servableId) {
        ChatModelCatalogService catalog = mock(ChatModelCatalogService.class);
        Choice servable = new Choice(servableId, "openai", servableId.substring("llmrouter.".length()),
                "gpt-x", "configured", true, "", "release", "server_catalog", false,
                List.of(), List.of(), true, true, Map.of());
        when(catalog.resolve(eq(modelId), any())).thenReturn(Optional.empty());
        when(catalog.resolve(eq(servableId), any())).thenReturn(Optional.of(servable));
        // The fallback helper's catalog servable check uses the 1-arg overload.
        when(catalog.resolve(eq(servableId))).thenReturn(Optional.of(servable));
        when(catalog.resolve(eq(modelId))).thenReturn(Optional.empty());
        when(catalog.failureCode(isNull())).thenReturn("model_unavailable");
        return catalog;
    }

    @Test
    void defaultedStrictUnservableFallsBackToFirstServableApiFirstRoute() throws Exception {
        ChatModelCatalogService catalog = catalogMissing("ghost-default-model", "llmrouter.api3");
        ChatWorkflow wf = newWorkflow(catalog);
        ChatRequestDto req = ChatRequestDto.builder().message("").model("ghost-default-model")
                .strictModelSelection(true).build();
        // The original request carried no model: the model came from saved defaults.
        req.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of()));
        try {
            wf.continueChat(req, k -> List.of());
        } catch (Throwable downstream) {
            // The gate applies the fallback before any downstream stage can run;
            // downstream NPEs on an Objenesis skeleton are tolerated here.
        }
        assertEquals("llmrouter.api3", req.getModel(),
                "defaulted unservable strict model must fall back at the entry gate");
        assertEquals(false, req.isStrictModelSelection(),
                "fallback selection is policy-preferred, not user-strict");
    }

    @Test
    void explicitStrictUnservableStillThrows() throws Exception {
        ChatModelCatalogService catalog = catalogMissing("ghost-explicit-model", "llmrouter.api3");
        ChatWorkflow wf = newWorkflow(catalog);
        ChatRequestDto req = ChatRequestDto.builder().message("").model("ghost-explicit-model")
                .strictModelSelection(true).build();
        // Explicit request model -> unchanged strict behaviour.
        req.bindChatSettingsSnapshot(new ChatRequestDto.ChatSettingsSnapshot(
                Map.of(), Map.of(), Map.of("model", "ghost-explicit-model")));
        ModelSelectionException ex = assertThrows(ModelSelectionException.class,
                () -> wf.continueChat(req, k -> List.of()));
        assertEquals("model_unavailable", ex.code());
        assertEquals("ghost-explicit-model", req.getModel());
    }
}
