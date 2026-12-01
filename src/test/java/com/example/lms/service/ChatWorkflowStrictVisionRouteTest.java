package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.*;
import java.lang.reflect.InvocationTargetException;
import org.junit.jupiter.api.Test;
import com.example.lms.llm.ModelSelectionException;

class ChatWorkflowStrictVisionRouteTest {
    private static ChatModelCatalogService.Choice choice(String id, String model, boolean selectable) {
        return new ChatModelCatalogService.Choice(id, "synthetic-api", "synthetic-endpoint", model,
                "configured", selectable, selectable ? "" : "route_disabled", "synthetic", "fixture");
    }
    private static String select(String id, String vision, ChatModelCatalogService.Choice choice) throws Exception {
        var method = ChatWorkflow.class.getDeclaredMethod("strictVisionRoute", String.class,
                String.class, ChatModelCatalogService.Choice.class);
        method.setAccessible(true);
        try { return (String) method.invoke(null, id, vision, choice); }
        catch (InvocationTargetException failure) {
            if (failure.getCause() instanceof RuntimeException cause) throw cause;
            throw failure;
        }
    }
    @Test void admittedApiAliasKeepsItsSelectedProviderRoute() throws Exception {
        assertEquals("llmrouter.synthetic-vision", select("llmrouter.synthetic-vision", "synthetic-vision-model",
                choice("llmrouter.synthetic-vision", "synthetic-vision-model", true)));
    }
    @Test void anotherConcreteModelRemainsRejected() {
        var failure = assertThrows(ModelSelectionException.class, () -> select("llmrouter.synthetic-vision",
                "configured-vision", choice("llmrouter.synthetic-vision", "another-model", true)));
        assertEquals("protocol_unsupported", failure.code());
    }
    @Test void missingDisabledAndWrongRouteChoicesCannotBypassAdmission() {
        assertThrows(ModelSelectionException.class, () -> select("llmrouter.synthetic-vision", "vision", null));
        assertThrows(ModelSelectionException.class, () -> select("llmrouter.synthetic-vision", "vision",
                choice("llmrouter.synthetic-vision", "vision", false)));
        assertThrows(ModelSelectionException.class, () -> select("llmrouter.synthetic-vision", "vision",
                choice("llmrouter.another-route", "vision", true)));
    }
    @Test void admittedConcreteLocalIdentityRemainsCompatible() throws Exception {
        assertEquals("synthetic-local-vision", select("synthetic-local-vision", "synthetic-local-vision",
                choice("synthetic-local-vision", "synthetic-local-vision", true)));
    }
}
