package com.example.lms.api;

import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatApiControllerLocalLlmTraceContractTest {

    @Test
    void syncFinalTraceRefreshesDebugCopilotBeforeSnapshotMeta() throws Exception {
        String source = Files.readString(
                Path.of("main/java/com/example/lms/api/ChatApiController.java"),
                StandardCharsets.UTF_8);
        int syncStart = source.indexOf("var syncDelivery = chatService.acceptedSyncDelivery(");
        int generation = source.indexOf("ChatResult result = chatService.continueChat(dtoForCall,", syncStart);
        int operatorRefresh = source.indexOf("debugCopilotService.maybeEnrichTrace()", generation);
        int finalBreadcrumb = source.indexOf("StageBoundaryBreadcrumbs.recordFromCurrentTrace(\"final\");", generation);
        int snapshot = source.indexOf("extraMeta = new java.util.LinkedHashMap<>(TraceStore.getAll());", generation);
        assertTrue(syncStart >= 0 && generation > syncStart, "accepted sync generation block not found");
        assertTrue(generation < operatorRefresh && operatorRefresh < finalBreadcrumb && finalBreadcrumb < snapshot,
                "sync final trace must refresh local LLM operator action before the breadcrumb and snapshot");
    }
}
