package com.example.lms.web;

import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChatFrontendStreamCancellationFocusedTest {

    @Test
    void cancelledStreamCannotRenderAfterANewerStreamStarts() throws Exception {
        String js = Files.readString(Path.of("main/resources/static/js/chat.js"), StandardCharsets.UTF_8);

        assertTrue(js.contains("function isActiveStreamRenderTarget(assistant, controller)"));
        assertTrue(js.contains("return assistant === activeStreamAssistant && controller === streamController"));
        String normalizedJs = js.replaceAll("\\s+", " ");
        assertTrue(normalizedJs.contains("if (isActiveStreamRenderTarget(assistant, currentStreamController)) {"
                + " updateRagProgress(cancelledStatus ? \"cancelled\" : effectiveType, eventPayload, statusSignal);"
                + " renderChatEvent(eventPayload, assistant, effectiveType, exactFinalRun);"));
    }

    @Test
    void transportLossRecoversOnlyTheExactRunWithoutStartingAnotherGeneration() throws Exception {
        String js = Files.readString(Path.of("main/resources/static/js/chat.js"), StandardCharsets.UTF_8);

        assertTrue(js.contains("async function recoverExactRunAfterTransportLoss(expectedRun, loaderId)"));
        assertTrue(js.contains("/api/chat/state?sessionId=${expectedRun.sessionId}"));
        assertTrue(js.contains("attach: true"));
        assertTrue(js.contains("runToken: expectedRun.runToken"));
        assertFalse(js.contains("const res = await apiCall(\"/api/chat\""));
    }

    @Test
    void transportDeadlineKeepsTheExactRunAvailableForRecovery() throws Exception {
        String js = Files.readString(Path.of("main/resources/static/js/chat.js"), StandardCharsets.UTF_8);
        String normalized = js.replaceAll("\\s+", " ");
        assertTrue(js.contains("return streamServerBudgetMs(payload);"));
        assertTrue(js.contains("meta[name=\"chat-request-budget-ms\"]"));
        assertTrue(normalized.contains("elapsedMs >= streamAbsoluteCeilingMs || transportIdleMs() >= effectiveDeadlineMs"));
        assertTrue(normalized.contains("const pendingRead = reader.read(); const read = clientDeadlinePromise == null"
                + " ? pendingRead : Promise.race([pendingRead, clientDeadlinePromise]);"));

        int deadline = js.indexOf("function triggerStreamClientDeadline(");
        int heartbeat = js.indexOf("let streamHeartbeatTimer", deadline);
        assertTrue(deadline >= 0 && heartbeat > deadline);
        String detach = js.substring(deadline, heartbeat);
        assertTrue(detach.contains("currentStreamController.abort()"));
        assertFalse(detach.contains("requestServerCancel"));
        assertFalse(detach.contains("clearActiveRunIdentity"));
        assertFalse(detach.contains("streamCancelRequested = true"));
        assertTrue(js.contains("await recoverExactRunAfterTransportLoss(expectedRun, loaderId)"));
        assertTrue(js.contains("await requestServerCancelWithTimeout(expectedRun.sessionId, expectedRun.runToken)"));
    }
}
