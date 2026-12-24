package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.RateLimitPolicy;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.search.NaverCredentialBridge;
import com.example.lms.trace.SafeRedactor;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Sinks;

import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import static java.util.concurrent.TimeUnit.SECONDS;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.CALLS_REAL_METHODS;
import static org.mockito.Mockito.mock;

class LiteNaverWireReceiptTest {
    private static final String ROWS = "web.naver.filter.runs";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void retainsSubscribedWireWhenResponseArrivesAfterSearchCloses() throws Exception {
        var fixture = new WireFixture(1);
        var trace = requestTrace();
        CompletableFuture<List<String>> result;
        try (var execution = beginHybridExecution()) {
            result = fixture.call();
            assertTrue(fixture.subscribed.await(3, SECONDS));
        }

        // Complete the same transport after the cutoff. Its response is real in the
        // fixture, but this request stopped observing before it arrived.
        fixture.respond(HttpStatus.SERVICE_UNAVAILABLE);
        assertThrows(ExecutionException.class, () -> result.get(3, SECONDS));
        var attempt = singleWire(trace);
        assertEquals(Boolean.TRUE, attempt.get("clientAttemptObserved"));
        assertEquals(Boolean.FALSE, attempt.get("providerReceiptObserved"));
        assertFalse(attempt.get("httpStatus") instanceof Number);
        assertEquals(trace.get("requestId"), attempt.get("requestId"));
        assertEquals(trace.get("retrievalExecutionId"), attempt.get("retrievalExecutionId"));
        assertEquals(trace.get("searchExecutionId"), attempt.get("searchExecutionId"));
        assertEquals(1, fixture.sends.get());

        var unrelated = new java.util.HashMap<>(trace);
        unrelated.put("requestId", SafeRedactor.hashValue("other request"));
        assertTrue(publicWires(unrelated).isEmpty());
    }

    @Test
    void replacesSubscribedWireByAttemptIdWhenResponseArrivesBeforeCutoff() throws Exception {
        var fixture = new WireFixture(1);
        var trace = requestTrace();
        Object attemptId;
        try (var execution = beginHybridExecution()) {
            var result = fixture.call();
            assertTrue(fixture.subscribed.await(3, SECONDS));
            attemptId = singleWire(trace).get("providerAttemptId");
            assertNotNull(attemptId);
            fixture.respond(HttpStatus.SERVICE_UNAVAILABLE);
            assertThrows(ExecutionException.class, () -> result.get(3, SECONDS));
        }

        var terminal = singleWire(trace);
        assertEquals(attemptId, terminal.get("providerAttemptId"));
        assertEquals(503, ((Number) terminal.get("httpStatus")).intValue());
        assertEquals(Boolean.TRUE, terminal.get("providerReceiptObserved"));
        assertEquals("PROVIDER_ERROR", terminal.get("failureClass"));
        assertEquals(1, ((List<?>) trace.get(ROWS)).size());
        assertEquals(1, fixture.sends.get());
    }

    @Test
    void admissionRejectionDoesNotClaimWireSubscription() throws Exception {
        var fixture = new WireFixture(0);
        var trace = requestTrace();
        try (var execution = beginHybridExecution()) {
            var result = fixture.call();
            assertThrows(ExecutionException.class, () -> result.get(3, SECONDS));
        }
        assertEquals(0, fixture.sends.get());
        assertTrue(publicWires(trace).isEmpty());
    }

    @Test
    void controllerPrefetchRetainsOneBoundBraveStartWithoutAProviderResponse() {
        var registry = new ChatRunRegistry();
        var request = new ChatRequestDto();
        request.setSessionId(93L);
        request.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forAdministrator("wire-fixture-owner"));
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(93L).context();
        try (var scope = ChatRunExecutionContext.bind(run)) {
            MDC.put("x-request-id", "wire-fixture-request");
            MDC.put("traceId", "wire-fixture-trace");
            String requestId = SafeRedactor.hashValue("wire-fixture-request");
            TraceStore.put("trace.id", SafeRedactor.hashValue("wire-fixture-trace"));
            TraceStore.put("requestId", requestId);
            String retrieval = SafeRedactor.hashValue("wire-fixture-retrieval");
            long started = System.currentTimeMillis();
            var pending = Map.<String, Object>of("provider", "brave", "requestId", requestId,
                    "retrievalExecutionId", retrieval, "searchExecutionId", SafeRedactor.hashValue("wire-fixture-search"),
                    "providerAttemptId", SafeRedactor.hashValue("wire-fixture-attempt"), "startedAtEpochMs", started,
                    "clientAttemptBoundary", "resttemplate_exchange", "clientAttemptObserved", true,
                    "providerReceiptObserved", false, "failureClass", "RESPONSE_NOT_OBSERVED");
            String rows = "web.brave.attempt.runs";
            TraceStore.put(rows, List.of(pending, pending,
                    variant(pending, "requestId", SafeRedactor.hashValue("foreign request")),
                    variant(pending, "httpStatus", 503), variant(pending, "clientAttemptObserved", false)));
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, started - 1, retrieval);
            var captured = ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request);
            assertNotNull(captured);
            TraceStore.put(rows, null);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            var projected = AnswerExecutionTrace.capture(TraceStore.context(), null, true, 0).searches();
            assertEquals(1, projected.size());
            var row = projected.get(0);
            assertEquals(pending.get("providerAttemptId"), row.get("providerAttemptId"));
            assertEquals("provider_wire", row.get("receiptKind"));
            assertEquals("RESPONSE_NOT_OBSERVED", row.get("failureClass"));
            assertEquals(false, row.get("providerReceiptObserved"));
            assertFalse(row.containsKey("httpStatus"));
            assertFalse(row.containsKey("finishedAtEpochMs"));
            assertFalse(row.containsKey("latencyMs"));
        } finally {
            MDC.remove("x-request-id");
            MDC.remove("traceId");
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void controllerPrefetchRetainsSubscribedNaverWireWhenBraveReceivesResponse() throws Exception {
        var fixture = new WireFixture(1);
        var trace = requestTrace();
        long started = System.currentTimeMillis();
        CompletableFuture<List<String>> response;
        try (var execution = beginHybridExecution()) {
            response = fixture.call();
            assertTrue(fixture.subscribed.await(3, SECONDS));
        }
        fixture.respond(HttpStatus.SERVICE_UNAVAILABLE);
        assertThrows(ExecutionException.class, () -> response.get(3, SECONDS));
        assertEquals(1, fixture.sends.get());
        var pending = ((List<?>) trace.get(ROWS)).get(0);
        assertTrue(pending instanceof Map<?, ?>);
        verifyNaverPrefetch((Map<?, ?>) pending, started, (String) trace.get("retrievalExecutionId"));
    }

    private static void verifyNaverPrefetch(Map<?, ?> pending, long started, String retrieval) {
        var registry = new ChatRunRegistry();
        var request = new ChatRequestDto();
        request.setSessionId(94L);
        request.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forAdministrator("naver-fixture-owner"));
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        try (var scope = ChatRunExecutionContext.bind(registry.beginOrJoin(94L).context())) {
            MDC.put("x-request-id", "fixture request");
            MDC.put("traceId", "naver-fixture-trace");
            TraceStore.put("trace.id", SafeRedactor.hashValue("naver-fixture-trace"));
            TraceStore.put(ROWS, List.of(pending, pending,
                    variant(pending, "finishedAtEpochMs", "unknown"),
                    variant(pending, "requestId", SafeRedactor.hashValue("foreign request")),
                    variant(pending, "retrievalExecutionId", SafeRedactor.hashValue("foreign retrieval")),
                    variant(pending, "httpStatus", 503), variant(pending, "clientAttemptObserved", false),
                    variant(pending, "clientAttemptBoundary", "cache"), variant(pending, "returnedCount", 1)));
            var brave = new java.util.HashMap<Object, Object>(pending);
            brave.putAll(Map.of("provider", "brave", "httpStatus", 200, "providerReceiptObserved", true,
                    "providerAttemptId", SafeRedactor.hashValue("brave response"), "finishedAtEpochMs", pending.get("startedAtEpochMs"),
                    "outcome", "OK", "afterFilterCount", 1, "clientAttemptBoundary", "resttemplate_exchange"));
            TraceStore.put("web.brave.attempt.runs", List.of(brave));
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, started - 1, retrieval);
            var captured = ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request);
            assertNotNull(captured);
            assertEquals(2, captured.rows().getOrDefault(ROWS, List.of()).size());
            TraceStore.put(ROWS, null);
            TraceStore.put("web.brave.attempt.runs", null);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            var row = singleWire(TraceStore.context());
            assertEquals(pending.get("providerAttemptId"), row.get("providerAttemptId"));
            assertEquals("RESPONSE_NOT_OBSERVED", row.get("failureClass"));
            assertEquals(false, row.get("providerReceiptObserved"));
            for (String unavailable : List.of("httpStatus", "finishedAtEpochMs", "latencyMs", "returnedCount")) {
                assertFalse(row.containsKey(unavailable), unavailable);
            }
            assertTrue(AnswerExecutionTrace.capture(TraceStore.context(), null, true, 0).searches().stream()
                    .anyMatch(observed -> "brave".equals(observed.get("provider")) && Long.valueOf(200L).equals(observed.get("httpStatus"))));
        } finally {
            MDC.remove("x-request-id");
            MDC.remove("traceId");
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    private static Map<Object, Object> variant(Map<?, ?> row, String key, Object value) {
        var updated = new java.util.HashMap<Object, Object>(row);
        updated.put(key, value);
        return updated;
    }

    private static Map<String, Object> requestTrace() {
        TraceStore.put("requestId", SafeRedactor.hashValue("fixture request"));
        TraceStore.put("retrievalExecutionId", SafeRedactor.hashValue("fixture retrieval"));
        TraceStore.put("searchExecutionId", SafeRedactor.hashValue("fixture search"));
        TraceStore.put("web.boundedRoute", true);
        return TraceStore.context();
    }

    private static AutoCloseable beginHybridExecution() throws ReflectiveOperationException {
        var type = Class.forName("com.example.lms.search.provider.HybridSearchExecution");
        var constructor = type.getDeclaredConstructor(TimeBudget.class);
        constructor.setAccessible(true);
        return (AutoCloseable) constructor.newInstance(new TimeBudget(10_000L));
    }

    private static Map<String, Object> singleWire(Map<String, Object> trace) {
        var wires = publicWires(trace);
        assertEquals(1, wires.size());
        return wires.get(0);
    }

    private static List<Map<String, Object>> publicWires(Map<String, Object> trace) {
        return AnswerExecutionTrace.capture(trace, null, true, 0).searches().stream()
                .filter(row -> "naver".equals(row.get("provider")) && "provider_wire".equals(row.get("receiptKind")))
                .toList();
    }

    private static final class WireFixture {
        private final NaverSearchService service = mock(NaverSearchService.class, CALLS_REAL_METHODS);
        private final CountDownLatch subscribed = new CountDownLatch(1);
        private final Sinks.One<ClientResponse> reply = Sinks.one();
        private final AtomicInteger sends = new AtomicInteger();

        private WireFixture(int permits) {
            WebClient client = WebClient.builder().exchangeFunction(request -> Mono.defer(() -> {
                sends.incrementAndGet();
                return reply.asMono().doOnRequest(ignored -> subscribed.countDown());
            })).build();
            ReflectionTestUtils.setField(service, "web", client);
            ReflectionTestUtils.setField(service, "apiTimeoutMs", 10_000L);
            ReflectionTestUtils.setField(service, "ratePolicy", mock(RateLimitPolicy.class));
            ReflectionTestUtils.setField(service, "searchProvider", "openapi");
            ReflectionTestUtils.setField(service, "openApiBaseUrl", "https://naver.invalid");
            ReflectionTestUtils.setField(service, "naverKeys", List.of(
                    new NaverCredentialBridge.Credential("fixture-client", "fixture-proof")));
            ReflectionTestUtils.setField(service, "keyCursor", new AtomicLong());
            ReflectionTestUtils.setField(service, "admissionWaiters", new AtomicInteger());
            ReflectionTestUtils.setField(service, "REQUEST_SEMAPHORE", new Semaphore(permits));
        }

        private CompletableFuture<List<String>> call() {
            Mono<List<String>> call = ReflectionTestUtils.invokeMethod(service, "callNaverApiMono",
                    "fixture identity", NaverSearchService.SearchPolicy.defaultStrict(), 3);
            return call.toFuture();
        }

        private void respond(HttpStatus status) {
            assertEquals(Sinks.EmitResult.OK, reply.tryEmitValue(ClientResponse.create(status).build()));
        }
    }
}
