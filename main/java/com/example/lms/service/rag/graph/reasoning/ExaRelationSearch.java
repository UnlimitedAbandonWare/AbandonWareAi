package com.example.lms.service.rag.graph.reasoning;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.config.ConfigValueGuards;
import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.util.HtmlTextUtil;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeoutException;

/** Bounded transport adapter for one already-vetted public relation-search query. */
public final class ExaRelationSearch {
    public static final URI DEFAULT_ENDPOINT = URI.create("https://api.exa.ai/search");
    static final int MAX_QUERY_CHARS = 4_096;
    static final int MAX_PAYLOAD_BYTES = 32 * 1024;
    static final int MAX_RESULTS = 10;
    static final int MAX_RESPONSE_BYTES = 256 * 1024;
    private static final int MAX_TITLE_CHARS = 160;
    private static final int MAX_HIGHLIGHT_CHARS = 420;
    private static final int MAX_CONTENT_CHARS = 700;
    private static final int MAX_HIGHLIGHTS_PER_RESULT = 2;
    private static final int MAX_URL_CHARS = 2_048;
    private static final long MAX_SEARCH_MS = 1_800;

    private final ProviderCredentialResolver credentialResolver;
    private final ObjectMapper mapper;
    private final Transport transport;
    private final URI endpoint;
    private final long timeoutMillis;

    public ExaRelationSearch(ProviderCredentialResolver credentialResolver, ObjectMapper mapper) {
        this(credentialResolver, mapper, javaNetTransport(defaultClient()), DEFAULT_ENDPOINT, MAX_SEARCH_MS);
    }

    ExaRelationSearch(ProviderCredentialResolver credentialResolver, ObjectMapper mapper,
            Transport transport, URI endpoint, long timeoutMillis) {
        this.credentialResolver = credentialResolver;
        this.mapper = mapper == null ? new ObjectMapper() : mapper;
        this.transport = transport;
        this.endpoint = endpoint;
        this.timeoutMillis = Math.max(1L, Math.min(MAX_SEARCH_MS, timeoutMillis));
    }

    public SearchResult search(String query, int maxResults, long availableMillis) {
        String text = query == null ? "" : query.strip();
        if (text.isEmpty() || text.length() > MAX_QUERY_CHARS || maxResults < 1) {
            return result(Outcome.UNSUPPORTED_QUERY, List.of(), 0, 0, false);
        }
        if (!validEndpoint(endpoint)) {
            return result(Outcome.INVALID_ENDPOINT, List.of(), 0, 0, false);
        }
        long waitMs = boundedWaitMillis(availableMillis);
        if (waitMs <= 0L) {
            return result(Outcome.TIMEOUT_OR_BUDGET, List.of(), 0, 0, false);
        }
        if (Thread.currentThread().isInterrupted() || transport == null) {
            return result(Outcome.CLIENT_CANCELLED, List.of(), 0, 0, false);
        }
        if (credentialResolver == null) {
            return result(Outcome.AUTH_OR_CONFIG, List.of(), 0, 0, false);
        }
        ProviderCredentialResolver.Resolution credential;
        try {
            credential = credentialResolver.resolve(ProviderCredentialResolver.Provider.EXA);
        } catch (RuntimeException failure) {
            return result(Outcome.AUTH_OR_CONFIG, List.of(), 0, 0, false);
        }
        if (credential == null || !credential.enabled() || ConfigValueGuards.isMissing(credential.valueOrNull())) {
            return result(Outcome.AUTH_OR_CONFIG, List.of(), 0, 0, false);
        }

        int limit = Math.min(MAX_RESULTS, maxResults);
        String payload;
        try {
            payload = mapper.writeValueAsString(requestPayload(text, limit));
        } catch (Exception failure) {
            return result(Outcome.LOCAL_ERROR, List.of(), 0, 0, false);
        }
        if (payload.getBytes(StandardCharsets.UTF_8).length > MAX_PAYLOAD_BYTES) {
            return result(Outcome.UNSUPPORTED_QUERY, List.of(), 0, 0, false);
        }
        HttpRequest request = HttpRequest.newBuilder(endpoint)
                .timeout(Duration.ofMillis(waitMs))
                .header("Content-Type", "application/json")
                .header("x-api-key", credential.valueOrNull())
                .POST(HttpRequest.BodyPublishers.ofString(payload, StandardCharsets.UTF_8))
                .build();

        TransportResponse response;
        try {
            response = transport.send(request);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return result(Outcome.CLIENT_CANCELLED, List.of(), 0, 0, true);
        } catch (Exception failure) {
            return result(classifyFailure(failure), List.of(), 0, 0, true);
        }
        if (response == null) {
            return result(Outcome.PROVIDER_ERROR, List.of(), 0, 0, true);
        }
        int status = response.statusCode();
        if (status < 200 || status >= 300) {
            return result(httpFailureOutcome(status), List.of(), status, 0, true);
        }
        byte[] body = response.body() == null ? new byte[0] : response.body();
        if (body.length > MAX_RESPONSE_BYTES) {
            return result(Outcome.RESPONSE_TOO_LARGE, List.of(), status, 0, true);
        }

        JsonNode rows;
        try {
            rows = mapper.readTree(body).path("results");
        } catch (Exception invalidJson) {
            return result(Outcome.PARSE_ERROR, List.of(), status, 0, true);
        }
        if (!rows.isArray()) {
            return result(Outcome.PARSE_ERROR, List.of(), status, 0, true);
        }
        List<Content> contents = contents(rows, limit);
        Outcome outcome = !contents.isEmpty() ? Outcome.OK : rows.isEmpty() ? Outcome.TRUE_ZERO : Outcome.FILTER_ZERO;
        return result(outcome, contents, status, rows.size(), true);
    }

    private static Map<String, Object> requestPayload(String query, int limit) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("query", query);
        payload.put("type", "auto");
        payload.put("numResults", limit);
        payload.put("contents", Map.of("highlights", true));
        return payload;
    }

    private long boundedWaitMillis(long availableMillis) {
        long wait = Math.max(0L, Math.min(availableMillis, timeoutMillis));
        TimeBudget budget = TimeBudgetContext.get();
        return budget == null ? wait : Math.min(wait, budget.remainingMillis());
    }

    private static List<Content> contents(JsonNode rows, int limit) {
        List<Content> out = new ArrayList<>(limit);
        Set<String> seen = new HashSet<>();
        for (JsonNode row : rows) {
            if (out.size() >= limit) {
                break;
            }
            String url = row.path("url").asText("").strip();
            if (!validResultUrl(url) || !seen.add(url)) {
                continue;
            }
            List<String> passages = new ArrayList<>(MAX_HIGHLIGHTS_PER_RESULT);
            for (JsonNode highlight : row.path("highlights")) {
                if (!highlight.isTextual()) {
                    continue;
                }
                String passage = boundedText(highlight.asText(), MAX_HIGHLIGHT_CHARS);
                if (!passage.isBlank()) {
                    passages.add(passage);
                }
                if (passages.size() == MAX_HIGHLIGHTS_PER_RESULT) {
                    break;
                }
            }
            if (passages.isEmpty()) {
                continue;
            }
            String text = boundedText(String.join(" ", passages), MAX_CONTENT_CHARS);
            Map<String, String> metadata = new LinkedHashMap<>();
            String title = boundedText(row.path("title").asText(""), MAX_TITLE_CHARS);
            if (!title.isBlank()) {
                metadata.put("title", title);
            }
            metadata.put("url", url);
            metadata.put("source", url);
            metadata.put("provider", "exa");
            String publishedDate = boundedText(row.path("publishedDate").asText(""), 64);
            if (!publishedDate.isBlank()) {
                metadata.put("publishedDate", publishedDate);
            }
            out.add(Content.from(TextSegment.from(text, Metadata.from(metadata))));
        }
        return List.copyOf(out);
    }

    private static String boundedText(String raw, int maxChars) {
        String cleaned = HtmlTextUtil.stripAndCollapse(raw).replaceAll("\\s+", " ").strip();
        return cleaned.length() <= maxChars ? cleaned : cleaned.substring(0, maxChars);
    }

    private static boolean validEndpoint(URI uri) {
        return uri != null && uri.isAbsolute() && uri.getHost() != null && uri.getUserInfo() == null
                && uri.getRawFragment() == null && uri.getRawQuery() == null
                && "https".equalsIgnoreCase(uri.getScheme());
    }

    private static boolean validResultUrl(String url) {
        if (url == null || url.isBlank() || url.length() > MAX_URL_CHARS) {
            return false;
        }
        try {
            URI uri = URI.create(url);
            return uri.isAbsolute() && uri.getHost() != null && uri.getUserInfo() == null
                    && ("https".equalsIgnoreCase(uri.getScheme()) || "http".equalsIgnoreCase(uri.getScheme()));
        } catch (IllegalArgumentException malformed) {
            return false;
        }
    }

    private static Outcome httpFailureOutcome(int status) {
        return switch (status) {
            case 401, 403 -> Outcome.AUTH_OR_CONFIG;
            case 429 -> Outcome.RATE_LIMIT;
            case 408, 504 -> Outcome.TIMEOUT_OR_BUDGET;
            default -> Outcome.PROVIDER_ERROR;
        };
    }

    private static Outcome classifyFailure(Throwable failure) {
        for (Throwable current = failure; current != null; current = current.getCause()) {
            if (current instanceof ResponseSizeLimitException) {
                return Outcome.RESPONSE_TOO_LARGE;
            }
            if (current instanceof HttpTimeoutException || current instanceof TimeoutException) {
                return Outcome.TIMEOUT_OR_BUDGET;
            }
            if (current instanceof InterruptedException) {
                return Outcome.CLIENT_CANCELLED;
            }
        }
        return Outcome.PROVIDER_ERROR;
    }

    private static SearchResult result(Outcome outcome, List<Content> contents, int httpStatus,
            int returnedCount, boolean attempted) {
        return new SearchResult(outcome, contents, httpStatus, Math.max(0, returnedCount), attempted);
    }

    private static HttpClient defaultClient() {
        return HttpClient.newBuilder()
                .connectTimeout(Duration.ofMillis(800))
                .followRedirects(HttpClient.Redirect.NEVER)
                .build();
    }

    private static Transport javaNetTransport(HttpClient client) {
        return request -> {
            HttpResponse<byte[]> response = client.send(request, boundedBodyHandler());
            return new TransportResponse(response.statusCode(), response.body());
        };
    }

    private static HttpResponse.BodyHandler<byte[]> boundedBodyHandler() {
        return responseInfo -> {
            int status = responseInfo.statusCode();
            if (status >= 200 && status < 300) {
                return new BoundedBodySubscriber(MAX_RESPONSE_BYTES);
            }
            return HttpResponse.BodySubscribers.replacing(new byte[0]);
        };
    }

    private static final class BoundedBodySubscriber implements HttpResponse.BodySubscriber<byte[]> {
        private final HttpResponse.BodySubscriber<byte[]> delegate = HttpResponse.BodySubscribers.ofByteArray();
        private final long maxBytes;
        private Flow.Subscription subscription;
        private long seenBytes;

        private BoundedBodySubscriber(long maxBytes) {
            this.maxBytes = maxBytes;
        }

        @Override
        public CompletionStage<byte[]> getBody() {
            return delegate.getBody();
        }

        @Override
        public void onSubscribe(Flow.Subscription subscription) {
            this.subscription = subscription;
            delegate.onSubscribe(subscription);
        }

        @Override
        public void onNext(List<ByteBuffer> buffers) {
            long incoming = 0L;
            for (ByteBuffer buffer : buffers) {
                incoming += buffer.remaining();
            }
            if (incoming > maxBytes - seenBytes) {
                if (subscription != null) {
                    subscription.cancel();
                }
                delegate.onError(new ResponseSizeLimitException());
                return;
            }
            seenBytes += incoming;
            delegate.onNext(buffers);
        }

        @Override
        public void onError(Throwable failure) {
            delegate.onError(failure);
        }

        @Override
        public void onComplete() {
            delegate.onComplete();
        }
    }

    private static final class ResponseSizeLimitException extends IOException {
        private ResponseSizeLimitException() {
            super("exa-response-size-limit");
        }
    }

    public enum Outcome {
        OK,
        TRUE_ZERO,
        FILTER_ZERO,
        UNSUPPORTED_QUERY,
        INVALID_ENDPOINT,
        AUTH_OR_CONFIG,
        TIMEOUT_OR_BUDGET,
        CLIENT_CANCELLED,
        RATE_LIMIT,
        RESPONSE_TOO_LARGE,
        PARSE_ERROR,
        PROVIDER_ERROR,
        LOCAL_ERROR
    }

    public record TransportResponse(int statusCode, byte[] body) {
        public TransportResponse {
            body = body == null ? new byte[0] : body.clone();
        }
    }

    @FunctionalInterface
    public interface Transport {
        TransportResponse send(HttpRequest request) throws Exception;
    }

    public record SearchResult(Outcome outcome, List<Content> contents, int httpStatus, int returnedCount,
                               boolean attempted) {
        public SearchResult {
            contents = contents == null ? List.of() : List.copyOf(contents);
        }
    }
}
