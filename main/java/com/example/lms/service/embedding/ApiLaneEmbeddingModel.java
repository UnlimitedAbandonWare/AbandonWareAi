package com.example.lms.service.embedding;

import com.example.lms.search.TraceStore;
import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.AuthenticationException;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.exception.RateLimitException;
import dev.langchain4j.exception.UnresolvedModelServerException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.http.HttpTimeoutException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Supplier;

/**
 * Opt-in API-first lane for the query-time embedding
 * (SSOT: docs/agents-rules/DEMO1-EMBEDDING-API-FIRST.md).
 *
 * <p>Wraps the resolved local EmbeddingModel: exactly one API attempt per
 * call; on any API error the call falls back to the local delegate.
 * Authentication / rate-limit failures (401/403/429) trip the lane for the
 * rest of the run, so the API is never retried after them. Dimension
 * activation (API output dim vs vector index dim) is enforced at wiring time
 * in {@code LangChainConfig}; this class only ever fronts a matched lane.
 *
 * <p>When producer fingerprints are wired in, every returned embedding is
 * tagged ({@link FingerprintedEmbedding}) with the fingerprint of the
 * delegate that actually produced it, so a lane trip between embed and add
 * cannot stamp a segment with the post-trip fingerprint.
 */
public final class ApiLaneEmbeddingModel implements EmbeddingModel {

    private static final Logger log = LoggerFactory.getLogger(ApiLaneEmbeddingModel.class);
    private static final String TRACE_PREFIX = "embed.apiLane.";
    private static final ApiFailure NO_FAILURE = new ApiFailure("none", "none");

    private final String laneName;
    private final EmbeddingModel api;
    private final EmbeddingModel local;
    private final EmbeddingFingerprint apiFp;
    private final EmbeddingFingerprint localFp;
    private final AtomicReference<ApiFailure> laneTrip = new AtomicReference<>();
    private final AtomicBoolean fallbackLogged = new AtomicBoolean(false);

    public ApiLaneEmbeddingModel(String laneName, EmbeddingModel api, EmbeddingModel local) {
        this(laneName, api, local, null, null);
    }

    public ApiLaneEmbeddingModel(String laneName, EmbeddingModel api, EmbeddingModel local,
            EmbeddingFingerprint apiFp, EmbeddingFingerprint localFp) {
        this.laneName = (laneName == null || laneName.isBlank()) ? "query-embed-api" : laneName;
        this.api = Objects.requireNonNull(api, "api");
        this.local = Objects.requireNonNull(local, "local");
        this.apiFp = apiFp;
        this.localFp = localFp;
    }

    @Override
    public Response<Embedding> embed(String text) {
        return embedWithFallback("single", () -> tag(api.embed(text), apiFp), () -> tag(local.embed(text), localFp));
    }

    @Override
    public Response<Embedding> embed(TextSegment textSegment) {
        return embedWithFallback("single", () -> tag(api.embed(textSegment), apiFp),
                () -> tag(local.embed(textSegment), localFp));
    }

    @Override
    public Response<List<Embedding>> embedAll(List<TextSegment> textSegments) {
        return embedWithFallback("batch", () -> tagAll(api.embedAll(textSegments), apiFp),
                () -> tagAll(local.embedAll(textSegments), localFp));
    }

    private <T> Response<T> embedWithFallback(String stage, Supplier<Response<T>> apiCall,
            Supplier<Response<T>> localCall) {
        ApiFailure priorTrip = laneTrip.get();
        if (priorTrip != null) {
            return fallback(localCall, 0, priorTrip, 0L);
        }

        long startedNanos = System.nanoTime();
        Response<T> response;
        try {
            response = apiCall.get();
        } catch (RuntimeException | Error e) {
            ApiFailure failure = classify(e);
            if (failure.tripsLane()) {
                laneTrip.compareAndSet(null, failure);
            }
            if (fallbackLogged.compareAndSet(false, true)) {
                log.warn("[AWX][embed-api-lane] fallback lane={} stage={} reason={} -> local",
                        laneName, stage, failure.reason());
            }
            long entryMs = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedNanos);
            return fallback(localCall, 1, failure, entryMs);
        }
        trace(1, NO_FAILURE, 0L, "api");
        return response;
    }

    private static <T> Response<T> fallback(Supplier<Response<T>> localCall, int attempts, ApiFailure failure,
            long entryMs) {
        trace(attempts, failure, entryMs, "none");
        Response<T> response = localCall.get();
        TraceStore.put(TRACE_PREFIX + "servingProvider", "local");
        return response;
    }

    private static void trace(int attempts, ApiFailure failure, long entryMs, String provider) {
        TraceStore.put(TRACE_PREFIX + "attempts", attempts);
        TraceStore.put(TRACE_PREFIX + "fallbackUsed", failure != NO_FAILURE);
        TraceStore.put(TRACE_PREFIX + "fallbackCategory", failure.category());
        TraceStore.put(TRACE_PREFIX + "fallbackReason", failure.reason());
        TraceStore.put(TRACE_PREFIX + "fallbackEntryMs", entryMs);
        TraceStore.put(TRACE_PREFIX + "servingProvider", provider);
    }

    private static ApiFailure classify(Throwable error) {
        ApiFailure failure = new ApiFailure("other_error", "unknown");
        Set<Throwable> seen = Collections.newSetFromMap(new IdentityHashMap<>());
        for (Throwable cur = error; cur != null && seen.add(cur); cur = cur.getCause()) {
            if (cur instanceof HttpException http) {
                ApiFailure httpFailure = classifyStatus(http.statusCode());
                if (httpFailure.tripsLane()) {
                    return httpFailure;
                }
                if (!failure.tripsLane() && (httpFailure.category().equals("timeout")
                        || failure.category().equals("other_error"))) {
                    failure = httpFailure;
                }
            } else if (cur instanceof AuthenticationException) {
                failure = new ApiFailure("auth_error", "AuthenticationException");
            } else if (cur instanceof RateLimitException) {
                failure = new ApiFailure("rate_limit", "RateLimitException");
            } else if (!failure.tripsLane()) {
                failure = classifyTransient(cur, failure);
            }
        }
        return failure;
    }

    private static ApiFailure classifyStatus(int status) {
        String category = switch (status) {
            case 401, 403 -> "auth_error";
            case 429 -> "rate_limit";
            case 408 -> "timeout";
            default -> "other_error";
        };
        return new ApiFailure(category, "http_" + status);
    }

    private static ApiFailure classifyTransient(Throwable cause, ApiFailure current) {
        if (current.category().equals("timeout")) {
            return current;
        }
        if (cause instanceof HttpTimeoutException) {
            return new ApiFailure("timeout", "HttpTimeoutException");
        }
        if (cause instanceof SocketTimeoutException) {
            return new ApiFailure("timeout", "SocketTimeoutException");
        }
        if (cause instanceof TimeoutException || cause instanceof dev.langchain4j.exception.TimeoutException) {
            return new ApiFailure("timeout", "TimeoutException");
        }
        if (cause instanceof UnresolvedModelServerException) {
            return new ApiFailure("network_error", "UnresolvedModelServerException");
        }
        if (cause instanceof IOException && current.category().equals("other_error")) {
            return new ApiFailure("network_error", "IOException");
        }
        return current;
    }

    private record ApiFailure(String category, String reason) {
        boolean tripsLane() {
            return category.equals("auth_error") || category.equals("rate_limit");
        }
    }

    private static Response<Embedding> tag(Response<Embedding> r, EmbeddingFingerprint fp) {
        Embedding e = r == null ? null : r.content();
        if (e == null || fp == null) {
            return r;
        }
        return Response.from(new FingerprintedEmbedding(e.vector(), fp),
                r.tokenUsage(), r.finishReason(), r.metadata());
    }

    private static Response<List<Embedding>> tagAll(Response<List<Embedding>> r, EmbeddingFingerprint fp) {
        List<Embedding> content = r == null ? null : r.content();
        if (content == null || fp == null) {
            return r;
        }
        List<Embedding> tagged = new ArrayList<>(content.size());
        for (Embedding e : content) {
            tagged.add(e == null ? null : new FingerprintedEmbedding(e.vector(), fp));
        }
        return Response.from(tagged, r.tokenUsage(), r.finishReason(), r.metadata());
    }

    public boolean isLaneDown() {
        return laneTrip.get() != null;
    }

    public EmbeddingModel apiDelegate() {
        return api;
    }

    public EmbeddingModel localDelegate() {
        return local;
    }
}
