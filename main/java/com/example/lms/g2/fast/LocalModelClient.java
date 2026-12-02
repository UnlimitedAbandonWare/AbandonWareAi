package com.example.lms.g2.fast;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Local small-model stage (e.g. Ollama on 127.0.0.1:11434).
 * <p>Compiles and runs without any local model installed: {@link #available()}
 * probes fail soft (cached, short timeout), and {@link #generate} throws
 * {@link Failure} with a machine reason instead of ever surfacing stack traces
 * to callers. Streaming chunks flow to {@link G2FastResult.TokenSink} so the
 * router can measure first-token latency (~0.1s warm target).</p>
 */
public interface LocalModelClient {

    /** Cheap, cached liveness probe. Never throws. */
    boolean available();

    /**
     * Generate a short answer. Implementations must honor {@code budget} and may
     * emit tokens to {@code sink} as they arrive. Throws {@link Failure} on any
     * timeout/unavailable/bad-output condition — callers treat it as "try next".
     */
    Reply generate(String prompt, Duration budget, G2FastResult.TokenSink sink) throws Failure;

    /** Local model reply; {@code firstTokenMs} is -1 when not measurable. */
    record Reply(String content, String model, long firstTokenMs) {
        public Reply {
            content = content == null ? "" : content;
            model = model == null ? "unknown" : model;
        }
    }

    /** Bounded failure with a short reason code; messages never echo prompts. */
    final class Failure extends Exception {
        private final String reason;
        public Failure(String reason, String detail) {
            super(detail);
            this.reason = reason == null ? "other" : reason;
        }
        public Failure(String reason, String detail, Throwable cause) {
            super(detail, cause);
            this.reason = reason == null ? "other" : reason;
        }
        public String reason() { return reason; }
    }

    /** Disabled/absent local model. Always reports unavailable and fails fast. */
    static LocalModelClient disabled(String reason) {
        final String r = reason == null ? "disabled" : reason;
        return new LocalModelClient() {
            @Override public boolean available() { return false; }
            @Override public Reply generate(String prompt, Duration budget,
                    G2FastResult.TokenSink sink) throws Failure {
                throw new Failure(r, "local model disabled");
            }
        };
    }

    /**
     * Ollama HTTP client. Uses {@code GET {base}/api/version} for liveness and
     * {@code POST {base}/api/generate} with {@code stream:true} (NDJSON chunks).
     * All timeouts are caller-budgeted; no retries on 4xx/5xx/timeout.
     */
    final class Ollama implements LocalModelClient {
        private static final ObjectMapper MAPPER = new ObjectMapper();
        private static final int MAX_REPLY_CHARS = 1200;

        private final URI base;
        private final String model;
        private final Duration connectTimeout;
        private final Duration probeTtl;
        private final HttpClient http;
        private final ExecutorService io;
        private final AtomicLong probeDeadline = new AtomicLong(0L);
        private volatile boolean probeOk;

        public Ollama(String baseUrl, String model, Duration connectTimeout, Duration probeTtl) {
            String b = baseUrl == null || baseUrl.isBlank()
                    ? "http://127.0.0.1:11434" : baseUrl.strip();
            if (b.endsWith("/")) b = b.substring(0, b.length() - 1);
            this.base = URI.create(b);
            this.model = model == null ? "" : model.strip();
            this.connectTimeout = connectTimeout == null || connectTimeout.isNegative()
                    ? Duration.ofMillis(300) : connectTimeout;
            this.probeTtl = probeTtl == null || probeTtl.isNegative()
                    ? Duration.ofSeconds(30) : probeTtl;
            this.io = Executors.newSingleThreadExecutor(r -> {
                Thread t = new Thread(r, "g2-fast-ollama");
                t.setDaemon(true);
                return t;
            });
            // Keep HTTP continuations off the worker that blocks in send().
            this.http = HttpClient.newBuilder()
                    .connectTimeout(this.connectTimeout)
                    .build();
        }

        /** Stop the worker pool when the owning component closes. */
        public void close() {
            io.shutdownNow();
        }

        @Override
        public boolean available() {
            if (model.isBlank()) return false;
            long now = System.nanoTime();
            if (now < probeDeadline.get()) return probeOk;
            boolean ok;
            try {
                HttpRequest req = HttpRequest.newBuilder(base.resolve("/api/version"))
                        .timeout(connectTimeout).GET().build();
                HttpResponse<String> res = http.send(req,
                        HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
                ok = res.statusCode() == 200;
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                ok = false;
            } catch (Exception unavailable) {
                ok = false;
            }
            probeOk = ok;
            probeDeadline.set(now + probeTtl.toNanos());
            return ok;
        }

        @Override
        public Reply generate(String prompt, Duration budget, G2FastResult.TokenSink sink)
                throws Failure {
            Objects.requireNonNull(prompt, "prompt");
            Duration b = budget == null || budget.isNegative() || budget.isZero()
                    ? Duration.ofMillis(1500) : budget;
            if (model.isBlank()) throw new Failure("unavailable", "no local model configured");
            ObjectNode body = MAPPER.createObjectNode();
            body.put("model", model);
            body.put("prompt", prompt);
            body.put("stream", true);
            ObjectNode opts = body.putObject("options");
            opts.put("num_predict", 96);
            opts.put("temperature", 0.3);
            opts.put("num_ctx", 1024);
            final HttpRequest req;
            try {
                req = HttpRequest.newBuilder(base.resolve("/api/generate"))
                        .timeout(b.plusSeconds(1))
                        .header("Content-Type", "application/json")
                        .POST(HttpRequest.BodyPublishers.ofString(
                                MAPPER.writeValueAsString(body), StandardCharsets.UTF_8))
                        .build();
            } catch (Exception badRequest) {
                throw new Failure("bad_output", "request_build_failed", badRequest);
            }
            long deadline = System.nanoTime() + b.toNanos();
            var responseBody = new CompletableFuture<InputStream>();
            Future<Reply> task = io.submit(() -> stream(req, deadline, sink, responseBody));
            try {
                return task.get(Math.max(1L, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
            } catch (java.util.concurrent.TimeoutException timeout) {
                cancelStream(task, responseBody);
                throw new Failure("timeout", "local_model_budget_exceeded", timeout);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                cancelStream(task, responseBody);
                throw new Failure("interrupted", "caller_interrupted", interrupted);
            } catch (java.util.concurrent.ExecutionException failed) {
                task.cancel(false);
                Throwable cause = failed.getCause();
                if (cause instanceof Failure f) throw f;
                throw new Failure("unavailable", "local_model_call_failed",
                        cause == null ? failed : cause);
            }
        }

        private static void cancelStream(Future<Reply> task, CompletableFuture<InputStream> responseBody) {
            // Interrupt send() while waiting for headers; a blocked body read requires close().
            if (responseBody.cancel(false)) {
                task.cancel(true);
            } else {
                task.cancel(false);
                closeBody(responseBody.join());
            }
        }

        private static void closeBody(InputStream body) {
            try {
                body.close();
            } catch (IOException ignored) {
                // The exchange may have already ended while the caller was cancelling it.
            }
        }

        private Reply stream(HttpRequest req, long deadline, G2FastResult.TokenSink sink,
                CompletableFuture<InputStream> responseBody)
                throws Exception {
            long started = System.nanoTime();
            if (deadline - started <= 0 || responseBody.isCancelled()) {
                throw new Failure("timeout", "stream_deadline");
            }
            HttpResponse<InputStream> res = http.send(req, info -> HttpResponse.BodySubscribers.mapping(
                    HttpResponse.BodySubscribers.ofInputStream(), body -> {
                        // If cancellation won before registration, the handler must close this body.
                        if (!responseBody.complete(body)) closeBody(body);
                        return body;
                    }));
            if (res.statusCode() != 200) {
                closeBody(res.body());
                throw new Failure("unavailable", "http_" + res.statusCode());
            }
            long firstTokenMs = -1L;
            StringBuilder text = new StringBuilder(256);
            String observedModel = model;
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(res.body(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    if (System.nanoTime() > deadline) throw new Failure("timeout", "stream_deadline");
                    if (line.isBlank()) continue;
                    JsonNode node;
                    try { node = MAPPER.readTree(line); } catch (Exception bad) { continue; }
                    JsonNode err = node.get("error");
                    if (err != null && !err.isNull())
                        throw new Failure("bad_output", "ollama_error_field");
                    JsonNode chunk = node.get("response");
                    if (chunk != null && chunk.isTextual() && !chunk.asText().isEmpty()) {
                        String piece = chunk.asText();
                        if (firstTokenMs < 0)
                            firstTokenMs = TimeUnit.NANOSECONDS.toMillis(
                                    Math.max(0, System.nanoTime() - started));
                        if (sink != null) {
                            try { sink.onToken(piece); } catch (RuntimeException ignored) { }
                        }
                        text.append(piece);
                        if (text.length() > MAX_REPLY_CHARS) break;
                    }
                    JsonNode m = node.get("model");
                    if (m != null && m.isTextual() && !m.asText().isBlank())
                        observedModel = m.asText();
                    JsonNode done = node.get("done");
                    if (done != null && done.isBoolean() && done.asBoolean()) break;
                }
            }
            String content = text.toString().strip();
            if (content.isEmpty()) throw new Failure("bad_output", "empty_local_answer");
            return new Reply(content, observedModel, firstTokenMs);
        }
    }

    /** Build an Ollama client, or the disabled stub when misconfigured. */
    static LocalModelClient ollama(String baseUrl, String model,
            Duration connectTimeout, Duration probeTtl) {
        try {
            return new Ollama(baseUrl, model, connectTimeout, probeTtl);
        } catch (RuntimeException misconfigured) {
            return disabled("misconfigured");
        }
    }
}
