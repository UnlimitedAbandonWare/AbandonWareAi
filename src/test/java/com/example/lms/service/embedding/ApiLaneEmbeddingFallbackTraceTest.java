package com.example.lms.service.embedding;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.AuthenticationException;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.exception.RateLimitException;
import dev.langchain4j.exception.UnresolvedModelServerException;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import java.io.IOException;
import java.net.SocketTimeoutException;
import java.net.http.HttpTimeoutException;
import java.util.List;
import java.util.concurrent.TimeoutException;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertInstanceOf;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class ApiLaneEmbeddingFallbackTraceTest {

    private static final String TRACE = "embed.apiLane.";
    private static final TextSegment SEGMENT = TextSegment.from("segment");
    private static final Response<Embedding> API = Response.from(Embedding.from(new float[]{1, 0}));
    private static final Response<Embedding> LOCAL = Response.from(Embedding.from(new float[]{0, 1}));

    private final EmbeddingModel api = mock(EmbeddingModel.class);
    private final EmbeddingModel local = mock(EmbeddingModel.class);
    private final ApiLaneEmbeddingModel lane = new ApiLaneEmbeddingModel("test", api, local);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @MethodSource("terminalFailures")
    void terminalFailureFallsBackAndSkipsEveryLaterApiCall(RuntimeException failure, String category, String reason) {
        List<TextSegment> segments = List.of(SEGMENT);
        Response<List<Embedding>> localBatch = Response.from(List.of(LOCAL.content()));
        when(api.embed("text")).thenThrow(failure);
        when(local.embed("text")).thenReturn(LOCAL);
        when(local.embed(SEGMENT)).thenReturn(LOCAL);
        when(local.embedAll(segments)).thenReturn(localBatch);

        assertSame(LOCAL, lane.embed("text"));
        assertTrue(lane.isLaneDown());
        assertTrace(1, true, category, reason, "local");

        TraceStore.clear();
        assertSame(LOCAL, lane.embed(SEGMENT));
        assertTrace(0, true, category, reason, "local");
        assertEquals(0L, TraceStore.get(TRACE + "fallbackEntryMs"));

        assertSame(localBatch, lane.embedAll(segments));
        assertTrace(0, true, category, reason, "local");
        verify(api).embed("text");
        verifyNoMoreInteractions(api);
    }

    static Stream<Arguments> terminalFailures() {
        return Stream.of(
                Arguments.of(new HttpException(401, "fixture"), "auth_error", "http_401"),
                Arguments.of(new RuntimeException(new HttpException(403, "fixture")), "auth_error", "http_403"),
                Arguments.of(new RateLimitException(new HttpException(429, "fixture")), "rate_limit", "http_429"),
                Arguments.of(new AuthenticationException("fixture"), "auth_error", "AuthenticationException"),
                Arguments.of(new RateLimitException("fixture"), "rate_limit", "RateLimitException"));
    }

    @ParameterizedTest
    @MethodSource("transientFailures")
    void transientFailureFallsBackForOneCallAndNextCallUsesApi(Throwable failure, String category, String reason) {
        List<TextSegment> segments = List.of(SEGMENT);
        Response<List<Embedding>> localBatch = Response.from(List.of(LOCAL.content()));
        when(api.embedAll(segments)).thenThrow(new RuntimeException(failure));
        when(local.embedAll(segments)).thenReturn(localBatch);
        when(api.embed(SEGMENT)).thenReturn(API);

        assertSame(localBatch, lane.embedAll(segments));
        assertFalse(lane.isLaneDown());
        assertTrace(1, true, category, reason, "local");

        assertSame(API, lane.embed(SEGMENT));
        assertTrace(1, false, "none", "none", "api");
        assertEquals(0L, TraceStore.get(TRACE + "fallbackEntryMs"));
        verify(api).embedAll(segments);
        verify(api).embed(SEGMENT);
        verifyNoMoreInteractions(api);
    }

    static Stream<Arguments> transientFailures() {
        return Stream.of(
                Arguments.of(new HttpException(408, "fixture"), "timeout", "http_408"),
                Arguments.of(new TimeoutException("fixture"), "timeout", "TimeoutException"),
                Arguments.of(new dev.langchain4j.exception.TimeoutException("fixture"), "timeout", "TimeoutException"),
                Arguments.of(new IOException(new HttpTimeoutException("fixture")), "timeout", "HttpTimeoutException"),
                Arguments.of(new SocketTimeoutException("fixture"), "timeout", "SocketTimeoutException"),
                Arguments.of(new IOException("fixture"), "network_error", "IOException"),
                Arguments.of(new UnresolvedModelServerException("fixture"), "network_error", "UnresolvedModelServerException"),
                Arguments.of(new HttpException(500, "fixture"), "other_error", "http_500"));
    }

    @Test
    void failedLocalFallbackKeepsTheFailureTraceWithoutClaimingAProviderServed() {
        RuntimeException localFailure = new IllegalStateException("fixture");
        when(api.embed(SEGMENT)).thenThrow(new IllegalStateException("fixture"));
        when(local.embed(SEGMENT)).thenThrow(localFailure);

        assertSame(localFailure, assertThrows(IllegalStateException.class, () -> lane.embed(SEGMENT)));
        assertFalse(lane.isLaneDown());
        assertTrace(1, true, "other_error", "unknown", "none");
    }

    private static void assertTrace(int attempts, boolean fallbackUsed, String category, String reason, String provider) {
        assertEquals(attempts, TraceStore.get(TRACE + "attempts"));
        assertEquals(fallbackUsed, TraceStore.get(TRACE + "fallbackUsed"));
        assertEquals(category, TraceStore.get(TRACE + "fallbackCategory"));
        assertEquals(reason, TraceStore.get(TRACE + "fallbackReason"));
        assertTrue(assertInstanceOf(Long.class, TraceStore.get(TRACE + "fallbackEntryMs")) >= 0);
        assertEquals(provider, TraceStore.get(TRACE + "servingProvider"));
    }
}
