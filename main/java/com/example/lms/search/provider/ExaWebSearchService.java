package com.example.lms.search.provider;

import com.example.lms.guard.ProviderCredentialResolver;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.util.HtmlTextUtil;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.github.benmanes.caffeine.cache.Cache;
import com.github.benmanes.caffeine.cache.Caffeine;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Flow;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.LongSupplier;
import java.util.regex.Pattern;

/** Exa standard search mapped to the existing web evidence snippet contract. */
@Component
public final class ExaWebSearchService {
    private static final URI SEARCH = URI.create("https://api.exa.ai/search");
    private static final int MAX_QPS = 10;
    private static final int LITE_COST_MILLS = 4;
    private static final int AUTO_COST_MILLS = 7;
    private static final long STARTER_MONTHLY_ALLOWANCE_MILLS = 10_000;
    private static final long MAX_SEARCH_MS = 1_800;
    private static final int MAX_RESPONSE_BYTES = 256 * 1024;
    private static final long QPS_WINDOW_NANOS = TimeUnit.SECONDS.toNanos(1);
    private static final Pattern QUERY_OPERATORS = Pattern.compile(
            "(?i)(?<![\\p{L}\\p{N}_])(?:site|filetype|inurl|intitle|before|after|lang):"
                    + "|(?:^|\\s)[+-]\\S|[\"“”]");

    private final ProviderCredentialResolver credentialResolver;
    private final ObjectMapper mapper;
    private final HttpClient client;
    private final URI endpoint;
    private final LongSupplier nanoTime;
    private final Cache<SearchKey, List<String>> cache = Caffeine.newBuilder()
            .maximumSize(1_024).expireAfterWrite(Duration.ofMinutes(2)).build();
    private final Set<FlightKey> activeSearches = ConcurrentHashMap.newKeySet();
    private final ArrayDeque<Long> admissions = new ArrayDeque<>(MAX_QPS);

    private volatile long liteWaitMs = 500L;
    private long creditMills;
    private long cooldownStart;
    private long cooldownNanos;
    private String providerStop;

    @Autowired
    public ExaWebSearchService(ProviderCredentialResolver credentialResolver, ObjectMapper mapper,
            @Value("${gpt-search.exa.initial-allowance-mills:0}") long creditMills,
            @Value("${gpt-search.exa.starter-account-verified:false}") boolean starterAccountVerified) {
        this(credentialResolver, mapper, creditMills, starterAccountVerified,
                HttpClient.newBuilder().connectTimeout(Duration.ofMillis(800))
                        .followRedirects(HttpClient.Redirect.NEVER).build(), SEARCH, System::nanoTime);
    }

    ExaWebSearchService(ProviderCredentialResolver credentialResolver, ObjectMapper mapper, long creditMills,
            HttpClient client, URI endpoint, LongSupplier nanoTime) {
        this(credentialResolver, mapper, creditMills, true, client, endpoint, nanoTime);
    }

    ExaWebSearchService(ProviderCredentialResolver credentialResolver, ObjectMapper mapper, long creditMills,
            boolean starterAccountVerified, HttpClient client, URI endpoint, LongSupplier nanoTime) {
        this.credentialResolver = credentialResolver;
        this.mapper = mapper;
        this.creditMills = starterAccountVerified
                ? Math.max(0, Math.min(creditMills, STARTER_MONTHLY_ALLOWANCE_MILLS)) : 0L;
        this.client = client;
        this.endpoint = endpoint;
        this.nanoTime = nanoTime;
    }

    boolean canStartLiteSearch(String query) {
        return supportedQuery(query == null ? "" : query.strip()) && liteCapacityAvailable()
                && credentialResolver.resolve(ProviderCredentialResolver.Provider.EXA).enabled();
    }

    long liteWaitMs() {
        return liteWaitMs;
    }

    private synchronized void observeLiteWait(SearchKey key, SearchResult result, long started, long timeLeftMs) {
        if (!"lite".equals(key.type()) || !result.attempted()) return;
        long sample;
        if (result.httpStatus() == 200 && !result.snippets().isEmpty()) {
            sample = TimeUnit.NANOSECONDS.toMillis(nanoTime.getAsLong() - started) + 100L;
        } else if (result.httpStatus() == 0 && "TIMEOUT_OR_BUDGET".equals(result.outcome()) && timeLeftMs >= 350L) {
            sample = Math.max(liteWaitMs, timeLeftMs + 100L);
        } else {
            return;
        }
        sample = Math.max(350L, Math.min(650L, sample));
        liteWaitMs = (3L * liteWaitMs + sample + 3L) / 4L;
    }

    private synchronized boolean liteCapacityAvailable() {
        return admissionFailure(nanoTime.getAsLong(), LITE_COST_MILLS) == null;
    }

    private static boolean supportedQuery(String text) {
        return !text.isEmpty() && text.length() <= 4_096 && !QUERY_OPERATORS.matcher(text).find();
    }

    public SearchResult search(String query, int topK, boolean preferSemantic, long timeLeftMs) {
        String text = query == null ? "" : query.strip();
        if (!supportedQuery(text) || topK < 1) {
            return SearchResult.skipped("UNSUPPORTED_QUERY");
        }
        if (Thread.currentThread().isInterrupted()) return SearchResult.skipped("CLIENT_CANCELLED");
        if (timeLeftMs <= 0) return SearchResult.skipped("TIMEOUT_OR_BUDGET");
        var credential = credentialResolver.resolve(ProviderCredentialResolver.Provider.EXA);
        if (!credential.enabled()) return SearchResult.skipped("AUTH_OR_CONFIG");

        int limit = Math.min(10, topK);
        // Chat callers do not pass an authenticated reusable cache partition to this adapter.
        Object requestId = TraceStore.get("requestId");
        Object requestScope = requestId == null ? com.example.lms.service.chat.ChatRunExecutionContext.current()
                : String.valueOf(requestId);
        boolean useCache = requestScope == null
                && !com.example.lms.gptsearch.decision.SearchDecisionService.hasRecencyIntent(text);
        if (preferSemantic && useCache) {
            List<String> semanticHits = cache.getIfPresent(new SearchKey(text, limit, "auto"));
            if (semanticHits != null) return SearchResult.cached(semanticHits);
        }
        SearchKey key = new SearchKey(text, limit, chooseType(preferSemantic, timeLeftMs));
        List<String> hits = useCache ? cache.getIfPresent(key) : null;
        if (hits != null) return SearchResult.cached(hits);
        FlightKey flight = new FlightKey(text, limit, requestScope);
        if (!activeSearches.add(flight)) return SearchResult.skipped("DUPLICATE_IN_FLIGHT");
        try {
            hits = useCache ? cache.getIfPresent(key) : null;
            if (hits != null) return SearchResult.cached(hits);
            var request = request(key, credential.valueOrNull(), timeLeftMs);
            String denied = admit(key);
            if (denied != null) return SearchResult.skipped(denied);
            long started = nanoTime.getAsLong();
            SearchResult result = send(request, key.limit());
            observeLiteWait(key, result, started, timeLeftMs);
            if (useCache && !result.snippets().isEmpty()) cache.put(key, result.snippets());
            return result;
        } catch (JsonProcessingException failure) {
            return SearchResult.skipped("REQUEST_ENCODING_ERROR");
        } catch (IllegalArgumentException failure) {
            return SearchResult.skipped("AUTH_OR_CONFIG");
        } finally {
            activeSearches.remove(flight);
        }
    }

    private synchronized String chooseType(boolean preferSemantic, long timeLeftMs) {
        return preferSemantic && timeLeftMs >= 1_200 && creditMills >= 1_000 ? "auto" : "lite";
    }

    private synchronized String admit(SearchKey key) {
        long now = nanoTime.getAsLong();
        int cost = "auto".equals(key.type()) ? AUTO_COST_MILLS : LITE_COST_MILLS;
        String failure = admissionFailure(now, cost);
        if (failure != null) return failure;
        while (!admissions.isEmpty() && now - admissions.peekFirst() >= QPS_WINDOW_NANOS) admissions.removeFirst();
        if (Thread.currentThread().isInterrupted()) return "CLIENT_CANCELLED";
        if (!SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), key.query())) return "TIMEOUT_OR_BUDGET";
        admissions.addLast(now);
        creditMills -= cost;
        return null;
    }

    private String admissionFailure(long now, int cost) {
        if (providerStop != null) return providerStop;
        if (cooldownNanos > 0 && now - cooldownStart < cooldownNanos) return "RATE_LIMIT";
        if (creditMills < cost) return "LOCAL_BUDGET_EXHAUSTED";
        if (admissions.size() >= MAX_QPS && now - admissions.peekFirst() < QPS_WINDOW_NANOS) return "RATE_LIMIT";
        return null;
    }

    private HttpRequest request(SearchKey key, String credential, long timeLeftMs) throws JsonProcessingException {
        var body = Map.of("query", key.query(), "numResults", key.limit(), "type", key.type(),
                "contents", Map.of("highlights", true));
        return HttpRequest.newBuilder(endpoint).timeout(Duration.ofMillis(Math.min(timeLeftMs, MAX_SEARCH_MS)))
                .header("Content-Type", "application/json")
                .header("x-api-key", credential)
                .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body))).build();
    }

    private SearchResult send(HttpRequest request, int limit) {
        var headerRejection = new AtomicReference<SearchResult>();
        java.util.concurrent.CompletableFuture<HttpResponse<String>> exchange;
        try {
            exchange = client.sendAsync(request, headers -> {
                int status = headers.statusCode();
                if (status >= 200 && status < 300) return new BoundedBody();
                String retryAfter = headers.headers().firstValue("Retry-After").orElse("");
                headerRejection.set(SearchResult.failed(classify(status, retryAfter), status));
                return HttpResponse.BodySubscribers.replacing("");
            });
        } catch (RuntimeException unavailable) {
            return SearchResult.failed("PROVIDER_ERROR", 0);
        }
        int status = 0;
        try {
            var response = exchange.get(request.timeout().orElseThrow().toMillis(), TimeUnit.MILLISECONDS);
            status = response.statusCode();
            if (headerRejection.get() != null) return headerRejection.get();
            JsonNode rows = mapper.readTree(response.body()).path("results");
            if (!rows.isArray()) return SearchResult.failed("PARSE_ERROR", status);
            var dates = new ArrayList<DatedSnippet>();
            List<String> snippets = evidence(rows, limit, dates);
            String outcome = snippets.isEmpty() ? (rows.isEmpty() ? "TRUE_ZERO" : "FILTER_ZERO") : "NONE";
            return new SearchResult(snippets, outcome, status, rows.size(), true, false, List.copyOf(dates));
        } catch (InterruptedException interrupted) {
            exchange.cancel(true);
            Thread.currentThread().interrupt();
            return SearchResult.failed("CLIENT_CANCELLED", status);
        } catch (TimeoutException timeout) {
            exchange.cancel(true);
            return headerRejection.get() == null
                    ? SearchResult.failed("TIMEOUT_OR_BUDGET", status) : headerRejection.get();
        } catch (ExecutionException failure) {
            if (headerRejection.get() != null) return headerRejection.get();
            String reason = failure.getCause() instanceof HttpTimeoutException ? "TIMEOUT_OR_BUDGET" : "PROVIDER_ERROR";
            return SearchResult.failed(reason, status);
        } catch (JsonProcessingException invalidJson) {
            return SearchResult.failed("PARSE_ERROR", status);
        } catch (RuntimeException failure) {
            return SearchResult.failed("PROVIDER_ERROR", status);
        }
    }

    private synchronized String classify(int status, String retryAfter) {
        return switch (status) {
            case 401, 403 -> providerStop = "AUTH_OR_CONFIG";
            case 402 -> providerStop = "PROVIDER_CREDITS_EXHAUSTED";
            case 429 -> {
                cooldownStart = nanoTime.getAsLong();
                cooldownNanos = TimeUnit.SECONDS.toNanos(retryAfterSeconds(retryAfter));
                yield "RATE_LIMIT";
            }
            case 408, 504 -> "TIMEOUT_OR_BUDGET";
            default -> "PROVIDER_ERROR";
        };
    }

    private static long retryAfterSeconds(String header) {
        if (header.isBlank()) return 60;
        try {
            return Math.max(1, Math.min(86_400, Long.parseLong(header)));
        } catch (NumberFormatException ignored) {
            try {
                long sec = Duration.between(ZonedDateTime.now(),
                        ZonedDateTime.parse(header, DateTimeFormatter.RFC_1123_DATE_TIME)).toSeconds();
                return Math.max(1, Math.min(86_400, sec + 1));
            } catch (java.time.DateTimeException invalid) {
                return 60;
            }
        }
    }

    private static List<String> evidence(JsonNode rows, int limit, List<DatedSnippet> dates) {
        Set<String> seen = new HashSet<>();
        List<String> snippets = new ArrayList<>(limit);
        for (JsonNode row : rows) {
            String url = row.path("url").asText("").strip();
            if (!validUrl(url)) continue;
            List<String> passages = new ArrayList<>();
            for (JsonNode highlight : row.path("highlights")) {
                if (!highlight.isTextual()) continue;
                String passage = clean(highlight.asText(), 420);
                if (!passage.isBlank()) passages.add(passage);
                if (passages.size() == 2) break;
            }
            if (passages.isEmpty() || !seen.add(url)) continue;
            String title = clean(row.path("title").asText(""), 160);
            String prefix = title.isBlank() ? "" : "Title: " + title + "\n";
            String snippet = prefix + String.join(" ", passages) + "\nURL: " + url;
            snippets.add(snippet);
            Instant publishedAt = publicationTime(row.path("publishedDate"));
            if (publishedAt != null) dates.add(new DatedSnippet(snippet, publishedAt));
            if (snippets.size() == limit) break;
        }
        return List.copyOf(snippets);
    }

    private static Instant publicationTime(JsonNode field) {
        if (!field.isTextual()) return null;
        try {
            Instant time = OffsetDateTime.parse(field.textValue()).toInstant();
            return time.isAfter(Instant.now()) ? null : time;
        } catch (java.time.format.DateTimeParseException invalid) {
            return null;
        }
    }

    private static boolean validUrl(String url) {
        if (url.length() > 2_048) return false;
        try {
            var uri = URI.create(url);
            return uri.getHost() != null && uri.getUserInfo() == null
                    && ("https".equalsIgnoreCase(uri.getScheme()) || "http".equalsIgnoreCase(uri.getScheme()));
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    private static String clean(String text, int max) {
        String cleaned = HtmlTextUtil.stripAndCollapse(text).replaceAll("\\s+", " ").strip();
        return cleaned.substring(0, Math.min(cleaned.length(), max));
    }

    private record SearchKey(String query, int limit, String type) {}
    private record FlightKey(String query, int limit, Object requestScope) {}

    private static final class BoundedBody implements HttpResponse.BodySubscriber<String> {
        private final HttpResponse.BodySubscriber<byte[]> body = HttpResponse.BodySubscribers.ofByteArray();
        private Flow.Subscription subscription;
        private long remaining = MAX_RESPONSE_BYTES;

        @Override
        public CompletionStage<String> getBody() {
            return body.getBody().thenApply(bytes -> new String(bytes, StandardCharsets.UTF_8));
        }

        @Override
        public void onSubscribe(Flow.Subscription subscription) {
            this.subscription = subscription;
            body.onSubscribe(subscription);
        }

        @Override
        public void onNext(List<ByteBuffer> buffers) {
            for (ByteBuffer buffer : buffers) remaining -= buffer.remaining();
            if (remaining < 0) {
                subscription.cancel();
                body.onError(new IOException("exa-response-size-limit"));
                return;
            }
            body.onNext(buffers);
        }

        @Override public void onError(Throwable failure) { body.onError(failure); }
        @Override public void onComplete() { body.onComplete(); }
    }

    public record DatedSnippet(String snippet, Instant publishedAt) {}

    public record SearchResult(List<String> snippets, String outcome, int httpStatus, int returnedCount,
                               boolean attempted, boolean cacheHit, List<DatedSnippet> publicationDates) {
        public SearchResult(List<String> snippets, String outcome, int httpStatus, int returnedCount,
                            boolean attempted, boolean cacheHit) {
            this(snippets, outcome, httpStatus, returnedCount, attempted, cacheHit, List.of());
        }

        static SearchResult skipped(String outcome) {
            return new SearchResult(List.of(), outcome, 0, 0, false, false);
        }

        static SearchResult cached(List<String> snippets) {
            return new SearchResult(snippets, "CACHE_HIT", 0, 0, false, true);
        }

        static SearchResult failed(String outcome, int status) {
            return new SearchResult(List.of(), outcome, status, 0, true, false);
        }
    }
}
