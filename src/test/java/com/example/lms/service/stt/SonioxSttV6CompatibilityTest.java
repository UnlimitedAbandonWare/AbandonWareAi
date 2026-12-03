package com.example.lms.service.stt;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.netty.handler.codec.http.websocketx.TextWebSocketFrame;
import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.web.reactive.socket.client.ReactorNettyWebSocketClient;
import reactor.core.publisher.Flux;
import reactor.netty.DisposableServer;
import reactor.netty.http.server.HttpServer;

import static org.junit.jupiter.api.Assertions.*;

class SonioxSttV6CompatibilityTest {
    private static final Duration DEADLINE = Duration.ofSeconds(5);
    private final ObjectMapper json = new ObjectMapper();

    @ParameterizedTest
    @CsvSource({"stt-rt-v6,ko,안녕,하세요", "stt-rt-v5,en,hello,' world'"})
    void sendsSelectedModelAndLanguageAndClosesUtterances(
            String model, String language, String text, String draft) throws Exception {
        var configuration = new CompletableFuture<String>();
        var frames = Flux.just(
                "{\"tokens\":[{\"text\":\"%s\",\"is_final\":true,\"start_ms\":0,\"end_ms\":10},"
                        .formatted(text) + "{\"text\":\"%s\",\"is_final\":false}]}".formatted(draft),
                "{\"tokens\":[{\"text\":\"<end>\",\"is_final\":true}]}",
                "{\"tokens\":[{\"text\":\"hello\",\"is_final\":true,\"start_ms\":20,\"end_ms\":30},"
                        + "{\"text\":\"<fin>\",\"is_final\":true}]}",
                "{\"tokens\":[{\"text\":\"done\",\"is_final\":true,\"start_ms\":40,\"end_ms\":50}],\"finished\":true}");
        var readyToSend = reactor.core.publisher.Sinks.<Void>one();
        var seenText = new java.util.concurrent.CopyOnWriteArrayList<String>();
        var closeSeen = new CompletableFuture<Integer>();
        var server = loopback().handle((request, response) -> response.sendWebsocket((in, out) -> {
            reactor.core.publisher.Mono<Void> inbound = in.receiveFrames()
                    .doOnNext(frame -> {
                        if (frame instanceof TextWebSocketFrame textFrame) {
                            seenText.add(textFrame.text());
                            if (seenText.size() == 1) {
                                configuration.complete(textFrame.text());
                            } else if (seenText.size() == 2) {
                                readyToSend.tryEmitEmpty();
                            }
                        }
                    })
                    .then();
            reactor.core.publisher.Mono<Void> close = in.receiveCloseStatus()
                    .doOnNext(status -> closeSeen.complete(status.code()))
                    .then();
            reactor.core.publisher.Mono<Void> outbound = readyToSend.asMono()
                    .thenMany(frames.concatMap(f -> out.sendString(reactor.core.publisher.Mono.just(f))))
                    .then(reactor.core.publisher.Mono.never());
            return reactor.core.publisher.Mono.firstWithSignal(reactor.core.publisher.Mono.when(inbound, close), outbound);
        })).bindNow(DEADLINE);
        try {
            var service = service(model, server.port());
            assertTrue(service.isConfigured());
            var connected = new AtomicInteger();
            var transcripts = service.transcribePcm16Mono(Flux.just(new byte[640]), connected::incrementAndGet, language)
                    .collectList().block(DEADLINE);
            assertEquals(List.of(
                    new SonioxSttService.Transcript(text + draft, false, 0),
                    new SonioxSttService.Transcript(text, true, 0),
                    new SonioxSttService.Transcript("hello", true, 1),
                    new SonioxSttService.Transcript("done", true, 2)), transcripts);
            var config = json.readTree(configuration.get(5, TimeUnit.SECONDS));
            assertEquals(model, config.path("model").asText());
            assertEquals(language, config.path("language_hints").get(0).asText());
            assertEquals(1, config.path("language_hints").size());
            assertEquals("", seenText.get(1));
            assertEquals(1, connected.get());
            assertTrue(List.of(1000, 1005).contains(closeSeen.get(5, TimeUnit.SECONDS)));
        } finally {
            server.disposeNow(DEADLINE);
        }
    }

    @ParameterizedTest
    @CsvSource({"401,auth_failed", "403,auth_failed", "429,rate_limited"})
    void sanitizesRejectedUpgradeAndDoesNotRetry(int status, String reason) {
        var attempts = new AtomicInteger();
        DisposableServer server = loopback().handle((request, response) -> {
            attempts.incrementAndGet();
            return response.status(status).send();
        }).bindNow(DEADLINE);
        try {
            assertFailure(service("stt-rt-v6", server.port()), reason);
            assertEquals(1, attempts.get());
        } finally {
            server.disposeNow(DEADLINE);
        }
    }

    @ParameterizedTest
    @CsvSource({"400,invalid_request,audio_format_invalid", "401,authentication_error,auth_failed",
            "403,authentication_error,auth_failed", "429,rate_limit_exceeded,rate_limited"})
    void mapsProviderErrorFrames(int status, String type, String reason) throws Exception {
        String error = "{\"error_code\":" + status + ",\"error_type\":\"" + type + "\"}";
        DisposableServer server = loopback().handle((request, response) -> response.sendWebsocket((in, out) -> {
            var sendError = reactor.core.publisher.Sinks.<Void>one();
            reactor.core.publisher.Mono<Void> inbound = in.receiveFrames()
                    .doOnNext(frame -> {
                        if (frame instanceof TextWebSocketFrame) {
                            sendError.tryEmitEmpty();
                        }
                    })
                    .then();
            reactor.core.publisher.Mono<Void> outbound = sendError.asMono()
                    .then(out.sendString(reactor.core.publisher.Mono.just(error)).then())
                    .then(reactor.core.publisher.Mono.<Void>never());
            return reactor.core.publisher.Mono.firstWithSignal(inbound, outbound);
        })).bindNow(DEADLINE);
        try {
            var failure = assertThrows(RuntimeException.class, () ->
                    service("stt-rt-v6", server.port())
                            .transcribePcm16Mono(Flux.just(new byte[640]), () -> {})
                            .collectList().block(DEADLINE));
            assertEquals("soniox:" + reason, failure.getMessage());
        } finally {
            server.disposeNow(DEADLINE);
        }
    }

    @Test
    void sendsKeepaliveWhileAudioStreamRemainsOpen() throws Exception {
        var keepalive = new CompletableFuture<String>();
        DisposableServer server = loopback().handle((request, response) -> response.sendWebsocket((in, out) ->
                in.receiveFrames()
                        .doOnNext(frame -> {
                            if (frame instanceof TextWebSocketFrame textFrame
                                    && textFrame.text().equals("{\"type\":\"keepalive\"}")) {
                                keepalive.complete(textFrame.text());
                            }
                        })
                        .then()))
                .bindNow(DEADLINE);
        var subscription = service("stt-rt-v6", server.port())
                .transcribePcm16Mono(Flux.never(), () -> {})
                .subscribe();
        try {
            assertEquals("{\"type\":\"keepalive\"}", keepalive.get(7, TimeUnit.SECONDS));
        } finally {
            subscription.dispose();
            server.disposeNow(DEADLINE);
        }
    }

    @Test
    void defaultIsV5AndInvalidModelFailsBeforeConnecting() throws Exception {
        var parameters = SonioxSttService.class.getConstructor(ObjectMapper.class, String.class,
                boolean.class, String.class, String.class).getParameters();
        assertEquals("${soniox.stt.model:${SONIOX_STT_MODEL:stt-rt-v5}}",
                parameters[3].getAnnotation(org.springframework.beans.factory.annotation.Value.class).value());
        var invalid = service("unlisted-model", 1);
        assertFalse(invalid.isConfigured());
        assertEquals("invalid_model", invalid.disabledReason());
        assertFailure(invalid, "invalid_model");
    }

    private void assertFailure(SonioxSttService service, String reason) {
        var failure = assertThrows(RuntimeException.class, () ->
                service.transcribePcm16Mono(Flux.just(new byte[640]), () -> fail("Unexpected connection"))
                        .collectList().block(DEADLINE));
        assertEquals("soniox:" + reason, failure.getMessage());
    }

    private SonioxSttService service(String model, int port) {
        return new SonioxSttService(json, java.util.UUID.randomUUID().toString(), true, model, "us",
                new ReactorNettyWebSocketClient(), URI.create("ws://127.0.0.1:" + port + "/stt"));
    }

    private static HttpServer loopback() {
        return HttpServer.create().host("127.0.0.1").port(0);
    }
}
