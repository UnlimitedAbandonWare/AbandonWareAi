package com.example.lms.rulebreaker;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Proxy;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Semaphore;

@Component
@ConditionalOnProperty(name = "awx.rule-breaker.console.enabled", havingValue = "true")
class RuleBreakerClient {
    static final String MODEL_NAME = "[a-zA-Z0-9][a-zA-Z0-9._/:-]{0,127}";
    private final ObjectMapper mapper;
    private final int enginePort;
    private final int ollamaPort;
    private final List<String> allowedModels;
    private final Semaphore inference = new Semaphore(1);

    RuleBreakerClient(ObjectMapper mapper,
                      @Value("${awx.rule-breaker.console.engine-port:18290}") int enginePort,
                      @Value("${awx.rule-breaker.console.ollama-port:11438}") int ollamaPort,
                      @Value("${awx.rule-breaker.console.models:hermes4:14b-q5,hermes3:8b,qwen3.6-27b-coding:q4_k_m,qwen3.5:9b}") String models) {
        this.mapper = mapper;
        this.enginePort = port(enginePort);
        this.ollamaPort = port(ollamaPort);
        this.allowedModels = Arrays.stream(models.split(",")).map(String::trim)
                .filter(model -> model.matches(MODEL_NAME)).distinct().toList();
    }

    JsonNode engine(String path) throws IOException {
        return json(enginePort, path, null);
    }

    JsonNode submit(Map<String, Object> task) throws IOException {
        return json(enginePort, "/runs", task);
    }

    List<String> models() throws IOException {
        var available = new ArrayList<String>();
        for (var model : json(ollamaPort, "/api/tags", null).path("models")) {
            available.add(model.path("name").asText());
        }
        return allowedModels.stream().filter(available::contains).toList();
    }

    void streamChat(String model, List<RuleBreakerConsoleController.Message> messages, OutputStream output)
            throws IOException {
        if (!inference.tryAcquire()) {
            event(output, "problem", "model_busy");
            return;
        }
        try {
            readChat(model, messages, output);
        } catch (UpstreamFailure e) {
            event(output, "problem", e.reason());
        } catch (IOException e) {
            event(output, "problem", "model_stream_interrupted");
        } finally {
            inference.release();
        }
    }

    private void readChat(String model, List<RuleBreakerConsoleController.Message> messages, OutputStream output)
            throws IOException {
        var request = Map.of("model", model, "messages", messages, "stream", true, "keep_alive", 0,
                "options", Map.of("num_ctx", 4096, "num_predict", 512));
        var connection = connect(ollamaPort, "/api/chat", request, 90_000);
        try (var reader = new BufferedReader(new InputStreamReader(connection.getInputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                var chunk = mapper.readTree(line);
                if (chunk.hasNonNull("error")) {
                    event(output, "problem", "model_generation_failed");
                    return;
                }
                String content = chunk.path("message").path("content").asText();
                if (!content.isEmpty()) {
                    event(output, "delta", content);
                }
                if (chunk.path("done").asBoolean()) {
                    event(output, "done", chunk.path("model").asText());
                    return;
                }
            }
            event(output, "problem", "model_stream_interrupted");
        } finally {
            connection.disconnect();
        }
    }

    void event(OutputStream output, String name, Object data) throws IOException {
        output.write(("event: " + name + "\ndata: " + mapper.writeValueAsString(data) + "\n\n")
                .getBytes(StandardCharsets.UTF_8));
        output.flush();
    }

    private JsonNode json(int port, String path, Object body) throws IOException {
        var connection = connect(port, path, body, 7_000);
        try (var input = connection.getInputStream()) {
            int maxBytes = 8 * 1024 * 1024;
            byte[] bytes = input.readNBytes(maxBytes + 1);
            if (bytes.length > maxBytes) {
                throw new IOException("Upstream response limit exceeded");
            }
            return mapper.readTree(bytes);
        } finally {
            connection.disconnect();
        }
    }

    private HttpURLConnection connect(int port, String path, Object body, int readTimeout) throws IOException {
        var url = URI.create("http://127.0.0.1:" + port + path).toURL();
        var connection = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
        connection.setInstanceFollowRedirects(false);
        connection.setConnectTimeout(2_000);
        connection.setReadTimeout(readTimeout);
        try {
            if (body != null) {
                byte[] bytes = mapper.writeValueAsBytes(body);
                connection.setRequestMethod("POST");
                connection.setDoOutput(true);
                connection.setFixedLengthStreamingMode(bytes.length);
                connection.setRequestProperty("Content-Type", "application/json");
                try (var sink = connection.getOutputStream()) {
                    sink.write(bytes);
                }
            }
            int status = connection.getResponseCode();
            if (status < 200 || status >= 300) {
                throw new UpstreamFailure(status);
            }
            return connection;
        } catch (IOException e) {
            connection.disconnect();
            throw e;
        }
    }

    private static int port(int port) {
        if (port < 1 || port > 65535) throw new IllegalArgumentException("Invalid console upstream port");
        return port;
    }

    static final class UpstreamFailure extends IOException {
        private final int status;

        UpstreamFailure(int status) {
            this.status = status;
        }

        int status() {
            return status;
        }

        String reason() {
            return switch (status) {
                case 401, 403 -> "provider_auth_denied";
                case 429 -> "provider_rate_limited";
                default -> "upstream_unavailable";
            };
        }
    }
}
