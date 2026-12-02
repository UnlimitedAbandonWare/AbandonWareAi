package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.trace.SafeRedactor;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

import static org.assertj.core.api.Assertions.assertThat;

class FreshnessTraceIsolationTest {
    private static final String REQUEST_ID = "freshness-fixture-request";
    private static final String TRACE_ID = "freshness-fixture-trace";
    private static final String BEFORE = "chat.search.freshnessStateBefore";
    private static final String CODEX_KEYS = "web.codex.adoptedContentKeys";
    private static final String CONTENT_KEY = "url:example.org/reference#ver:" + "a".repeat(64);
    private static final Map<String, Long> METRICS = Map.of(
            "web.reconcile.sameUrlGroups", 1L, "web.reconcile.exactDedupedCount", 0L,
            "web.reconcile.paraphraseDedupedCount", 2L, "web.reconcile.updatedSlotCount", 3L,
            "web.reconcile.complementaryCount", 4L, "web.reconcile.conflictCount", 5L,
            "web.reconcile.olderRejectedCount", 6L, "web.reconcile.corroboratedCount", 7L,
            "web.reconcile.elapsedMs", 1_000_000L);
    private static final Set<String> CONTENT_FIELDS = Set.of(
            "web.legacy.adoptedContentKeys", CODEX_KEYS, "web.codex.corroboratedContentKeys",
            "web.reconcile.conflictContentKeys");

    @Test
    void prefetchRestoresFreshnessFactsOnlyForTheMatchingRunOwnerRequestAndTrace() {
        var registry = new ChatRunRegistry();
        var otherRegistry = new ChatRunRegistry();
        var owner = AttachmentOwnerIdentity.forAdministrator("freshness-fixture-owner");
        var foreign = AttachmentOwnerIdentity.forAdministrator("freshness-fixture-foreign");
        var request = request(73L, owner);
        try {
            ReflectionTestUtils.setField(registry, "replayCapacity", 16);
            ReflectionTestUtils.setField(otherRegistry, "replayCapacity", 16);
            var run = registry.beginOrJoin(73L).context();
            var otherRun = otherRegistry.beginOrJoin(73L).context();
            try (var scope = ChatRunExecutionContext.bind(run)) {
                verifyPrefetchIsolation(request, request(73L, foreign), request(74L, owner), otherRun);
            }
        } finally {
            TraceStore.clear();
            MDC.remove("x-request-id");
            MDC.remove("traceId");
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
            ReflectionTestUtils.invokeMethod(otherRegistry, "shutdown");
        }
    }

    private static void verifyPrefetchIsolation(ChatRequestDto request, ChatRequestDto foreignOwner,
            ChatRequestDto foreignSession, ChatRunExecutionContext otherRun) {
        MDC.put("x-request-id", REQUEST_ID);
        MDC.put("traceId", TRACE_ID);
        TraceStore.put("trace.id", SafeRedactor.hashValue(TRACE_ID));
        TraceStore.put(BEFORE, "UNVERIFIED_RECENCY");
        METRICS.forEach(TraceStore::put);
        CONTENT_FIELDS.forEach(key -> TraceStore.putInternal(key, Set.of(CONTENT_KEY, 1, "x".repeat(321))));

        ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(
                request, System.currentTimeMillis() - 5, "hash:aaaaaaaaaaaa");
        var envelope = ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request);
        assertThat(envelope).isNotNull();
        assertThat(envelope.dynamicFacts()).containsEntry(BEFORE, "UNVERIFIED_RECENCY")
                .containsAllEntriesOf(METRICS);
        CONTENT_FIELDS.forEach(key -> assertThat(envelope.internalFacts()).containsEntry(key, Set.of(CONTENT_KEY)));

        TraceStore.put(BEFORE, null);
        METRICS.keySet().forEach(key -> TraceStore.put(key, null));
        CONTENT_FIELDS.forEach(key -> TraceStore.putInternal(key, null));
        assertRejected(foreignOwner, envelope);
        assertRejected(foreignSession, envelope);
        MDC.put("x-request-id", "freshness-foreign-request");
        assertRejected(request, envelope);
        MDC.put("x-request-id", REQUEST_ID);
        MDC.put("traceId", "freshness-foreign-trace");
        assertRejected(request, envelope);
        MDC.put("traceId", TRACE_ID);
        try (var scope = ChatRunExecutionContext.bind(otherRun)) {
            assertRejected(request, envelope);
        }

        assertThat(ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request)).isSameAs(envelope);
        ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, envelope);
        assertThat(TraceStore.get(BEFORE)).isEqualTo("UNVERIFIED_RECENCY");
        METRICS.forEach((key, count) -> assertThat(TraceStore.get(key)).isEqualTo(count));
        CONTENT_FIELDS.forEach(key -> assertThat(TraceStore.get(key)).isEqualTo(Set.of(CONTENT_KEY)));
    }

    private static void assertRejected(ChatRequestDto request,
            ChatWorkflowRequestTraceEnvelope.ControllerPrefetch envelope) {
        assertThat(ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request)).isNull();
        ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, envelope);
        assertThat(TraceStore.get(BEFORE)).isNull();
        METRICS.keySet().forEach(key -> assertThat(TraceStore.get(key)).isNull());
        CONTENT_FIELDS.forEach(key -> assertThat(TraceStore.get(key)).isNull());
    }

    @Test
    void publicReceiptRoundTripsFreshnessMetricsWithinTheByteLimitWithoutPrivateEvidence() {
        var source = new LinkedHashMap<String, Object>();
        source.put(BEFORE, "UNVERIFIED_RECENCY");
        source.put("chat.search.freshnessState", "FRESH_VERIFIED");
        source.putAll(METRICS);
        source.put(CODEX_KEYS, Set.of(CONTENT_KEY));
        source.put("web.codex.sourceUrls", Set.of("https://example.org/private-fixture"));
        source.put("web.codex.snippets", "synthetic private snippet");
        source.put("authorization", "synthetic private credential");

        var receipt = AnswerExecutionTrace.capture(source, null, true, 15);
        assertThat(receipt.facts()).containsEntry(BEFORE, "UNVERIFIED_RECENCY").containsAllEntriesOf(METRICS);
        String encoded = receipt.encode();
        assertThat(encoded).isNotNull();
        byte[] json = Base64.getUrlDecoder().decode(encoded);
        assertThat(json.length).isLessThanOrEqualTo(8_192);
        assertThat(new String(json, StandardCharsets.UTF_8)).doesNotContain(
                "example.org", "synthetic private snippet", "synthetic private credential", CODEX_KEYS);
        var decoded = AnswerExecutionTrace.decode(encoded);
        assertThat(decoded).isNotNull();
        assertThat(decoded.facts()).containsEntry(BEFORE, "UNVERIFIED_RECENCY")
                .containsEntry("chat.search.freshnessState", "FRESH_VERIFIED")
                .containsAllEntriesOf(METRICS);
    }

    private static ChatRequestDto request(long sessionId, AttachmentOwnerIdentity owner) {
        var request = new ChatRequestDto();
        request.setSessionId(sessionId);
        request.bindVerifiedRequestOwner(owner);
        return request;
    }
}
