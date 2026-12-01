package com.example.lms.service.embedding;

import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicBoolean;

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

    private final String laneName;
    private final EmbeddingModel api;
    private final EmbeddingModel local;
    private final EmbeddingFingerprint apiFp;
    private final EmbeddingFingerprint localFp;
    private final AtomicBoolean laneDown = new AtomicBoolean(false);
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
        if (laneDown.get()) {
            return tag(local.embed(text), localFp);
        }
        try {
            return tag(api.embed(text), apiFp);
        } catch (RuntimeException | Error e) {
            onApiFailure(e, "single");
            return tag(local.embed(text), localFp);
        }
    }

    @Override
    public Response<Embedding> embed(TextSegment textSegment) {
        if (laneDown.get()) {
            return tag(local.embed(textSegment), localFp);
        }
        try {
            return tag(api.embed(textSegment), apiFp);
        } catch (RuntimeException | Error e) {
            onApiFailure(e, "single");
            return tag(local.embed(textSegment), localFp);
        }
    }

    @Override
    public Response<List<Embedding>> embedAll(List<TextSegment> textSegments) {
        if (laneDown.get()) {
            return tagAll(local.embedAll(textSegments), localFp);
        }
        try {
            return tagAll(api.embedAll(textSegments), apiFp);
        } catch (RuntimeException | Error e) {
            onApiFailure(e, "batch");
            return tagAll(local.embedAll(textSegments), localFp);
        }
    }

    /** One attempt per call; 401/403/429 additionally trip the lane (no retry). */
    private void onApiFailure(Throwable t, String stage) {
        Integer status = httpStatus(t);
        if (status != null && (status == 401 || status == 403 || status == 429)) {
            laneDown.set(true);
        }
        if (fallbackLogged.compareAndSet(false, true)) {
            log.warn("[AWX][embed-api-lane] fallback lane={} stage={} reason={} -> local",
                    laneName, stage, reason(status, t));
        }
    }

    private static String reason(Integer status, Throwable t) {
        if (status != null) {
            return "http_" + status;
        }
        return t == null ? "unknown" : t.getClass().getSimpleName();
    }

    private static Integer httpStatus(Throwable t) {
        for (Throwable cur = t; cur != null; cur = cur.getCause()) {
            if (cur instanceof HttpException http) {
                return http.statusCode();
            }
        }
        return null;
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
        return laneDown.get();
    }

    public EmbeddingModel apiDelegate() {
        return api;
    }

    public EmbeddingModel localDelegate() {
        return local;
    }
}
