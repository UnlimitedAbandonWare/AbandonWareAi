package com.example.lms.api;

import com.example.lms.debug.ApiFailureRecorder;
import com.example.lms.debug.DebugEventStore;
import com.example.lms.dto.ChatStreamEvent.SearchProviderSnapshot;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.lang.reflect.Method;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class ExaSignalAndFailureTraceTest {
    private static final String ATTEMPTS = "web.exa.attempt.runs";
    private static final String LEGACY = "web.exa.runs";
    private static final String REQUEST_ID = "exa-test-request";
    private static final String SEARCH_ID = "hash:0123456789ab";
    private static final String ATTEMPT_ID = "hash:fedcba987654";
    private static final String SYNTHETIC_QUERY = "synthetic private search";
    private static final String SYNTHETIC_CREDENTIAL = "synthetic-credential-value";

    @TempDir
    Path tempDir;

    @Test
    void failureRecorderKeepsExaProviderAndRedactsFailureBodies() throws Exception {
        Path store = tempDir.resolve("api-failures.json");
        ApiFailureRecorder recorder = newRecorder(store);
        String body = "{\"error\":{\"message\":\"" + SYNTHETIC_QUERY + "\","
                + "\"requestId\":\"" + SYNTHETIC_CREDENTIAL + "\"}}";
        try {
            var unauthorized = recorder.record("exa", "exa-search", 401, body, null);
            var forbidden = recorder.record("exa", "exa-search", 403, body, null);
            var payment = recorder.record("exa", "exa-search", 402, body, null);
            var rateLimited = recorder.record("exa", "exa-search", 429, body, null);
            var timeout = recorder.recordSearch("exa", "exa-search", "TIMEOUT_OR_BUDGET");
            var skipped = recorder.recordSearch("exa", "exa-search", "AUTH_OR_CONFIG");

            assertIncident(unauthorized, 401, "authentication", "CONFIRMED");
            assertIncident(forbidden, 403, "permission_or_policy", "CONFIRMED");
            assertIncident(payment, 402, "payment_required", "CONFIRMED");
            assertIncident(rateLimited, 429, "quota_or_rate_limit", "CONFIRMED");
            assertIncident(timeout, null, "timeout", "SUSPECTED");
            assertIncident(skipped, null, "authentication", "CONFIRMED");

            recorder.recordSuccess("exa", "exa-search");
            assertThat(recorder.record("exa", "exa-search", 200, body, null)).isNull();
            assertThat(recorder.recordSearch("exa", "exa-search", "TRUE_ZERO")).isNull();
            assertThat(recorder.recordSearch("exa", "exa-search", "CACHE_HIT")).isNull();

            var rows = recorder.snapshot();
            assertThat(rows).hasSize(6);
            assertThat(rows).allSatisfy(row -> {
                assertThat(row.provider()).isEqualTo("exa");
                assertThat(row.model()).isEqualTo("exa-search");
                assertThat(row.consecutive()).isZero();
                assertThat(row.recoveredAt()).isNotBlank();
            });
        } finally {
            recorder.close();
        }

        String persisted = Files.readString(store);
        assertThat(persisted).contains("\"provider\":\"exa\"")
                .doesNotContain("\"provider\":\"unknown\"", SYNTHETIC_QUERY, SYNTHETIC_CREDENTIAL,
                        "Authorization", "apiKey", "query");
        assertThat(recorder.persistenceHealthy()).isTrue();
    }

    @Test
    void hybridRollupIncludesExaSkipAndNeverCopiesRawReasonText() throws Exception {
        try {
            TraceStore.clear();
            String rawReason = "apiKey=" + SYNTHETIC_CREDENTIAL + " " + SYNTHETIC_QUERY;
            TraceStore.put("web.exa.skipped", true);
            TraceStore.put("web.exa.skipped.reason", rawReason);

            invokeHybridWebRollup(List.of());

            assertThat(TraceStore.get("hybrid.web.outCount")).isEqualTo(0);
            assertThat(TraceStore.get("hybrid.web.starvation")).isEqualTo(true);
            assertThat(TraceStore.get("hybrid.web.provider.exa.skipped")).isEqualTo(true);
            String redactedReason = String.valueOf(TraceStore.get("hybrid.web.provider.exa.skipReason"));
            assertThat(redactedReason).startsWith("hash:")
                    .doesNotContain(SYNTHETIC_QUERY, SYNTHETIC_CREDENTIAL, "apiKey=");

            TraceStore.clear();
            TraceStore.put("web.exa.skipped.reason", "AUTH_OR_CONFIG");
            invokeHybridWebRollup(List.of());
            assertThat(TraceStore.get("hybrid.web.provider.exa.skipped")).isEqualTo(true);
            assertThat(TraceStore.get("hybrid.web.provider.exa.skipReason")).isEqualTo("AUTH_OR_CONFIG");
        } finally {
            TraceStore.clear();
        }
    }

    @ParameterizedTest
    @CsvSource({"OK, 3, 3", "TRUE_ZERO, 0, 0", "FILTER_ZERO, 3, 0"})
    void exa200AndZeroHitSignalOutcomesAreProjected(String outcome, int returned, int filtered) {
        var row = attempt(outcome, true, 200);
        row.put("returnedCount", returned);
        row.put("afterFilterCount", filtered);

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.outcome()).isEqualTo(outcome);
        assertThat(snapshot.httpStatus()).isEqualTo(200);
        assertThat(snapshot.returnedCount()).isEqualTo(returned);
        assertThat(snapshot.afterFilterCount()).isEqualTo(filtered);
        assertThat(snapshot.cacheHit()).isFalse();
    }

    @ParameterizedTest
    @CsvSource({"401, AUTH_OR_CONFIG", "403, AUTH_OR_CONFIG", "402, CREDIT_EXHAUSTED",
            "429, RATE_LIMIT", "0, TIMEOUT_OR_BUDGET"})
    void exaFailureSignalOutcomesAreProjected(int status, String reason) {
        var row = attempt("FAIL_SOFT", true, status);
        row.put("failureReason", reason);

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.outcome()).isEqualTo("FAIL_SOFT");
        assertThat(snapshot.failureReason()).isEqualTo(reason);
        assertThat(snapshot.httpStatus()).isEqualTo(status == 0 ? null : status);
        assertThat(snapshot.providerReceiptObserved()).isEqualTo(status != 0);
    }

    @Test
    void exaSkipAndCacheHitDoNotInventProviderReceipts() {
        var skippedRow = attempt("SKIPPED", false, 0);
        skippedRow.put("failureReason", "AUTH_OR_CONFIG");
        var skipped = onlySnapshot(ATTEMPTS, skippedRow);
        assertThat(skipped.outcome()).isEqualTo("SKIPPED");
        assertThat(skipped.failureReason()).isEqualTo("AUTH_OR_CONFIG");
        assertThat(skipped.clientAttemptObserved()).isFalse();
        assertThat(skipped.httpStatus()).isNull();

        var cacheRow = attempt("CACHE_HIT", false, 0);
        cacheRow.put("cacheHit", true);
        cacheRow.put("returnedCount", 2);
        var cache = onlySnapshot(ATTEMPTS, cacheRow);
        assertThat(cache.outcome()).isEqualTo("CACHE_HIT");
        assertThat(cache.cacheHit()).isTrue();
        assertThat(cache.returnedCount()).isEqualTo(2);
        assertThat(cache.httpStatus()).isNull();
    }

    @Test
    void legacyExaRowsRemainTheFallbackSignalShape() {
        var row = attempt("NONE", true, 200);
        row.put("failureClass", "NONE");
        row.put("resultCount", 3);

        var snapshot = onlySnapshot(LEGACY, row);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.outcome()).isEqualTo("OK");
        assertThat(snapshot.failureReason()).isNull();
        assertThat(snapshot.returnedCount()).isEqualTo(3);
        assertThat(snapshot.httpStatus()).isEqualTo(200);
    }

    @Test
    void signalSerializationLeavesOutRawQueriesAndCredentials() throws Exception {
        var row = attempt("FAIL_SOFT", true, 401);
        row.put("query", SYNTHETIC_QUERY);
        row.put("apiKey", SYNTHETIC_CREDENTIAL);
        row.put("providerAttemptId", SYNTHETIC_CREDENTIAL);
        row.put("failureReason", "Authorization: Bearer " + SYNTHETIC_CREDENTIAL);
        row.put("maskedBy", SYNTHETIC_CREDENTIAL);

        var snapshot = onlySnapshot(ATTEMPTS, row);
        String serialized = new ObjectMapper().writeValueAsString(snapshot);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.providerAttemptId()).isNull();
        assertThat(snapshot.maskedBy()).isNull();
        assertThat(serialized).contains("\"provider\":\"exa\"", "\"httpStatus\":401")
                .doesNotContain(SYNTHETIC_QUERY, SYNTHETIC_CREDENTIAL, "Authorization", "apiKey", "query",
                        REQUEST_ID, SEARCH_ID);
    }

    private static void assertIncident(ApiFailureRecorder.Incident row, Integer status, String category, String evidence) {
        assertThat(row).isNotNull();
        assertThat(row.provider()).isEqualTo("exa");
        assertThat(row.httpStatus()).isEqualTo(status);
        assertThat(row.category()).isEqualTo(category);
        assertThat(row.evidence()).isEqualTo(evidence);
    }

    private static ApiFailureRecorder newRecorder(Path path) throws Exception {
        var constructor = ApiFailureRecorder.class.getDeclaredConstructor(DebugEventStore.class, Path.class, Clock.class);
        constructor.setAccessible(true);
        return constructor.newInstance(null, path,
                Clock.fixed(Instant.parse("2026-12-01T00:00:00Z"), ZoneOffset.UTC));
    }

    private static void invokeHybridWebRollup(List<?> webResults) throws Exception {
        Class<?> type = Class.forName("com.example.lms.service.rag.HybridRetrieverTraceSuppressions");
        Method method = type.getDeclaredMethod("traceHybridWebRollup", List.class);
        method.setAccessible(true);
        method.invoke(null, webResults);
    }

    private static Map<String, Object> attempt(String outcome, boolean attempted, int httpStatus) {
        return new LinkedHashMap<>(Map.of(
                "requestId", REQUEST_ID,
                "searchExecutionId", SEARCH_ID,
                "providerAttemptId", ATTEMPT_ID,
                "outcome", outcome,
                "clientAttemptObserved", attempted,
                "providerReceiptObserved", httpStatus != 0,
                "httpStatus", httpStatus,
                "cacheHit", false));
    }

    private static SearchProviderSnapshot onlySnapshot(String key, Map<String, Object> row) {
        var providers = snapshots(Map.of(key, List.of(row)));
        assertThat(providers).hasSize(1);
        return providers.get(0);
    }

    private static List<SearchProviderSnapshot> snapshots(Map<String, Object> rows) {
        var meta = new LinkedHashMap<>(rows);
        meta.put("requestId", REQUEST_ID);
        meta.put("searchExecutionId", SEARCH_ID);
        meta.put("agent.webSearch.prompt.status", "OK");
        return ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, null).agentWebSearch().providers();
    }
}
