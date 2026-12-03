package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.http.WebSocket;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import reactor.core.publisher.Mono;
import reactor.netty.http.server.HttpServer;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class ConversateAsrBridgeV6Test {
    private static final Duration DEADLINE = Duration.ofSeconds(5);
    private final ObjectMapper json = new ObjectMapper();

    @ParameterizedTest
    @CsvSource({"stt-rt-v6,stt-rt-v6", "stt-rt-v5,stt-rt-v5", "stt-rt-v4,stt-rt-v4", "unknown,not_observed"})
    void projectsAllowlistedConfiguredModels(String configured, String expected) {
        var cloud = mock(ConversateCloudStt.class);
        when(cloud.diagnostics()).thenReturn(Map.of(
                "provider", "soniox", "model", configured, "routing", "fixed", "state", "ready"));
        var bridge = new ConversateAsrBridge(null, json, null, cloud);
        try {
            var diagnostics = bridge.displayDiagnostics(new ConversateSessionService.AudioMetrics(0, 0, 0, 0, 0, "READY"));
            assertEquals(expected, diagnostics.get("configuredCloudModel"));
            assertEquals("not_observed", diagnostics.get("model"));
            assertFalse(diagnostics.containsKey("modelEvidence"));
        } finally {
            bridge.close();
        }
    }

    @Test
    void finishesOnlyAfterTheCloseFrameSendCompletes() throws Exception {
        var server = HttpServer.create().host("127.0.0.1").port(0)
                .handle((request, response) -> response.sendWebsocket((in, out) ->
                        out.sendString(Mono.just("{\"type\":\"ready\"}")).then(in.receive().then())))
                .bindNow(DEADLINE);
        try {
            var endpoint = new SonioxSidecarManager.Endpoint(server.port(), UUID.randomUUID().toString());
            var transport = new SonioxNodeTransport(endpoint, json, event -> {}, reason -> fail(reason), DEADLINE);
            try {
                var websocket = mock(WebSocket.class);
                var closeSend = new CompletableFuture<WebSocket>();
                when(websocket.sendClose(1000, "finished")).thenReturn(closeSend);
                var finished = transport.finish();
                transport.onText(websocket, "{\"type\":\"finished\"}", true);
                verify(websocket).sendClose(1000, "finished");
                assertFalse(finished.isDone());
                closeSend.complete(websocket);
                assertNull(finished.get(5, TimeUnit.SECONDS));
            } finally {
                transport.close();
            }
        } finally {
            server.disposeNow(DEADLINE);
        }
    }

    @Test
    void failsFinishAndNotifiesListenerWhenCloseFrameSendFails() throws Exception {
        var server = HttpServer.create().host("127.0.0.1").port(0)
                .handle((request, response) -> response.sendWebsocket((in, out) ->
                        out.sendString(Mono.just("{\"type\":\"ready\"}")).then(in.receive().then())))
                .bindNow(DEADLINE);
        try {
            var failureEvent = new CompletableFuture<String>();
            var endpoint = new SonioxSidecarManager.Endpoint(server.port(), UUID.randomUUID().toString());
            var transport = new SonioxNodeTransport(endpoint, json, event -> {}, failureEvent::complete, DEADLINE);
            try {
                var websocket = mock(WebSocket.class);
                var closeSend = new CompletableFuture<WebSocket>();
                when(websocket.sendClose(1000, "finished")).thenReturn(closeSend);
                var finished = transport.finish();
                transport.onText(websocket, "{\"type\":\"finished\"}", true);
                assertTrue(transport.alive(), "transport stays open until sendClose settles so fail/timeout still fire");
                closeSend.completeExceptionally(new java.io.IOException("broken pipe"));
                var err = assertThrows( java.util.concurrent.ExecutionException.class,
                        () -> finished.get(5, TimeUnit.SECONDS));
                assertEquals("ASR_SIDECAR_FAILED", err.getCause().getMessage());
                assertEquals("ASR_SIDECAR_FAILED", failureEvent.get(5, TimeUnit.SECONDS));
                assertFalse(transport.alive());
            } finally {
                transport.close();
            }
        } finally {
            server.disposeNow(DEADLINE);
        }
    }

    @Test
    void timesOutFinishWhenCloseFrameSendStalls() throws Exception {
        var server = HttpServer.create().host("127.0.0.1").port(0)
                .handle((request, response) -> response.sendWebsocket((in, out) ->
                        out.sendString(Mono.just("{\"type\":\"ready\"}")).then(in.receive().then())))
                .bindNow(DEADLINE);
        try {
            var failureEvent = new CompletableFuture<String>();
            var endpoint = new SonioxSidecarManager.Endpoint(server.port(), UUID.randomUUID().toString());
            var transport = new SonioxNodeTransport(endpoint, json, event -> {}, failureEvent::complete, DEADLINE);
            try {
                var websocket = mock(WebSocket.class);
                var stalledClose = new CompletableFuture<WebSocket>();
                when(websocket.sendClose(1000, "finished")).thenReturn(stalledClose);
                var finished = transport.finish();
                transport.onText(websocket, "{\"type\":\"finished\"}", true);
                var err = assertThrows(java.util.concurrent.ExecutionException.class,
                        () -> finished.get(6, TimeUnit.SECONDS));
                assertEquals("ASR_FINISH_TIMEOUT", err.getCause().getMessage());
                assertEquals("ASR_FINISH_TIMEOUT", failureEvent.get(5, TimeUnit.SECONDS));
                assertFalse(transport.alive());
            } finally {
                transport.close();
            }
        } finally {
            server.disposeNow(DEADLINE);
        }
    }
}
