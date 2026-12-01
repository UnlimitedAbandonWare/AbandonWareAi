package com.example.lms.toolbelt;

import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import static org.junit.jupiter.api.Assertions.*;

/** Synthetic transport fixtures; actual Brave/Naver/Responses adapter tests are reused. */
class ProviderFixtureTest {
    static final class FakeProvider implements AutoCloseable {
        final AtomicInteger requests = new AtomicInteger();
        final HttpServer server;
        final java.util.concurrent.ExecutorService executor = Executors.newCachedThreadPool();
        FakeProvider(int status, String body, long delay) throws Exception {
            server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.setExecutor(executor);
            server.createContext("/", exchange -> {
                requests.incrementAndGet();
                try {
                    if (delay > 0) Thread.sleep(delay);
                    byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                    exchange.getResponseHeaders().set("Content-Type", "application/json");
                    exchange.sendResponseHeaders(status, bytes.length);
                    exchange.getResponseBody().write(bytes);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                } finally { exchange.close(); }
            });
            server.start();
        }
        URI uri() { return URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/"); }
        @Override public void close() { server.stop(0); executor.shutdownNow(); }
    }

    @ParameterizedTest @ValueSource(ints = {200, 401, 403, 429})
    void localStatusFixturesDoNotRetry(int status) throws Exception {
        try (var provider = new FakeProvider(status, "{\"items\":[]}", 0)) {
            var response = HttpClient.newHttpClient().send(HttpRequest.newBuilder(provider.uri())
                    .timeout(Duration.ofSeconds(2)).build(), HttpResponse.BodyHandlers.ofString());
            assertEquals(status, response.statusCode());
            assertEquals(1, provider.requests.get());
        }
    }

    @ParameterizedTest @ValueSource(strings = {"{\"items\":[]}", "{\"web\":{\"results\":[]}}",
            "{\"candidates\":[]}", "{\"data\":[]}", "{\"results\":[]}"})
    void emptyShapesRemainActualEmptyJson(String body) throws Exception {
        try (var provider = new FakeProvider(200, body, 0)) {
            var response = HttpClient.newHttpClient().send(HttpRequest.newBuilder(provider.uri()).build(),
                    HttpResponse.BodyHandlers.ofString());
            assertEquals(body, response.body());
        }
    }

    @ParameterizedTest @ValueSource(longs = {250})
    void timeoutFixtureUsesRealSocketAndCleansUp(long delay) throws Exception {
        try (var provider = new FakeProvider(200, "{}", delay)) {
            assertThrows(HttpTimeoutException.class, () -> HttpClient.newHttpClient().send(
                    HttpRequest.newBuilder(provider.uri()).timeout(Duration.ofMillis(30)).build(),
                    HttpResponse.BodyHandlers.ofString()));
        }
    }
}
