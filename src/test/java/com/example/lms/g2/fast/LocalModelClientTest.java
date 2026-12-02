package com.example.lms.g2.fast;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class LocalModelClientTest {
    @Test
    void ollamaSendsPostAndStreamsTokensWhileTheWorkerWaitsForHttp() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        AtomicReference<String> method = new AtomicReference<>();
        server.createContext("/api/version", exchange -> reply(exchange, "{\"version\":\"fixture\"}"));
        server.createContext("/api/generate", exchange -> {
            method.set(exchange.getRequestMethod());
            exchange.getRequestBody().readAllBytes();
            reply(exchange, "{\"response\":\"fixture \",\"model\":\"test-model\",\"done\":false}\n"
                    + "{\"response\":\"answer\",\"model\":\"test-model\",\"done\":true}\n");
        });
        server.start();
        var client = new LocalModelClient.Ollama(
                "http://127.0.0.1:" + server.getAddress().getPort(),
                "test-model", Duration.ofSeconds(2), Duration.ofSeconds(5));
        try {
            assertTrue(client.available());
            List<String> tokens = new ArrayList<>();
            var result = client.generate("test question", Duration.ofSeconds(2), tokens::add);
            assertEquals("POST", method.get());
            assertEquals("fixture answer", result.content());
            assertEquals("test-model", result.model());
            assertEquals(List.of("fixture ", "answer"), tokens);
            assertTrue(result.firstTokenMs() >= 0L);
        } finally {
            client.close();
            server.stop(0);
        }
    }

    @Test
    void aTimedOutBodyReleasesTheWorkerForTheFollowingRequest() throws Exception {
        followingRequestWhileEarlierBodyRemainsOpen();
    }

    @Test
    void anInterruptedCallerReleasesTheWorkerWhileTheServerIsWaitingToSendHeaders() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var handlers = Executors.newCachedThreadPool();
        server.setExecutor(handlers);
        var requestReceived = new CountDownLatch(1);
        var releaseHeaders = new CountDownLatch(1);
        var posts = new AtomicInteger();
        server.createContext("/api/generate", exchange -> {
            try (exchange) {
                exchange.getRequestBody().readAllBytes();
                if (posts.incrementAndGet() == 1) {
                    requestReceived.countDown();
                    if (!releaseHeaders.await(5, TimeUnit.SECONDS)) return;
                }
                reply(exchange, "{\"response\":\"next answer\",\"done\":true}\n");
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        });
        server.start();
        var client = new LocalModelClient.Ollama(
                "http://127.0.0.1:" + server.getAddress().getPort(),
                "test-model", Duration.ofSeconds(2), Duration.ofSeconds(5));
        var first = new FutureTask<>(() -> {
            var failure = assertThrows(LocalModelClient.Failure.class,
                    () -> client.generate("waiting for headers", Duration.ofSeconds(5), null));
            assertTrue(Thread.currentThread().isInterrupted());
            return failure.reason();
        });
        var caller = new Thread(first, "g2-interrupt-fixture");
        caller.start();
        try {
            assertTrue(requestReceived.await(2, TimeUnit.SECONDS));
            caller.interrupt();
            assertEquals("interrupted", first.get(1, TimeUnit.SECONDS));
            var following = assertDoesNotThrow(
                    () -> client.generate("following", Duration.ofMillis(500), null),
                    "The interrupted caller must release the worker before the first response headers");
            assertEquals("next answer", following.content());
            assertEquals(2, posts.get());
        } finally {
            releaseHeaders.countDown();
            client.close();
            server.stop(0);
            handlers.shutdownNow();
            caller.interrupt();
            caller.join(1000);
        }
    }

    long followingRequestWhileEarlierBodyRemainsOpen() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        var handlers = Executors.newCachedThreadPool();
        server.setExecutor(handlers);
        var releaseStalledBody = new CountDownLatch(1);
        var posts = new AtomicInteger();
        server.createContext("/api/generate", exchange -> {
            if (posts.incrementAndGet() == 1) {
                holdResponseBody(exchange, releaseStalledBody);
            } else {
                exchange.getRequestBody().readAllBytes();
                reply(exchange, "{\"response\":\"next \",\"done\":false}\n"
                        + "{\"response\":\"answer\",\"done\":true}\n");
            }
        });
        server.start();
        var client = new LocalModelClient.Ollama(
                "http://127.0.0.1:" + server.getAddress().getPort(),
                "test-model", Duration.ofSeconds(2), Duration.ofSeconds(5));
        try {
            List<String> stalledTokens = new CopyOnWriteArrayList<>();
            var failure = assertThrows(LocalModelClient.Failure.class,
                    () -> client.generate("stalled", Duration.ofSeconds(1), stalledTokens::add));
            assertEquals("timeout", failure.reason());
            assertEquals(List.of("partial"), stalledTokens);

            List<String> followingTokens = new ArrayList<>();
            long started = System.nanoTime();
            var following = assertDoesNotThrow(
                    () -> client.generate("following", Duration.ofMillis(500), followingTokens::add),
                    "The earlier response must release the worker while its server body remains open");
            long elapsed = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started);
            assertEquals("next answer", following.content());
            assertEquals(List.of("next ", "answer"), followingTokens);
            assertEquals(List.of("partial"), stalledTokens);
            assertEquals(2, posts.get());
            return elapsed;
        } finally {
            releaseStalledBody.countDown();
            client.close();
            server.stop(0);
            handlers.shutdownNow();
        }
    }

    private static void holdResponseBody(HttpExchange exchange, CountDownLatch release) throws IOException {
        try (exchange) {
            exchange.getRequestBody().readAllBytes();
            exchange.sendResponseHeaders(200, 0);
            var body = exchange.getResponseBody();
            body.write("{\"response\":\"partial\",\"done\":false}\n".getBytes(StandardCharsets.UTF_8));
            body.flush();
            release.await(5, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }

    private static void reply(HttpExchange exchange, String body) throws IOException {
        try (exchange) {
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            exchange.sendResponseHeaders(200, bytes.length);
            exchange.getResponseBody().write(bytes);
        }
    }
}
