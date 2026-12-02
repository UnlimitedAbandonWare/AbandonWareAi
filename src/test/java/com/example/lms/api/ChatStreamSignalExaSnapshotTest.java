package com.example.lms.api;

import com.example.lms.dto.ChatStreamEvent.SearchProviderSnapshot;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class ChatStreamSignalExaSnapshotTest {
    private static final String ATTEMPTS = "web.exa.attempt.runs";
    private static final String LEGACY = "web.exa.runs";
    private static final String REQUEST_ID = "test-request-1";
    private static final String SEARCH_ID = "hash:0123456789ab";
    private static final String ATTEMPT_ID = "hash:fedcba987654";

    @ParameterizedTest
    @CsvSource({"OK, 4, 3", "TRUE_ZERO, 0, 0", "FILTER_ZERO, 4, 0"})
    void projectsObserved200Outcomes(String outcome, int returned, int filtered) {
        var row = attempt(outcome, true, 200);
        row.put("returnedCount", returned);
        row.put("afterFilterCount", filtered);

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.outcome()).isEqualTo(outcome);
        assertThat(snapshot.httpStatus()).isEqualTo(200);
        assertThat(snapshot.clientAttemptObserved()).isTrue();
        assertThat(snapshot.providerReceiptObserved()).isTrue();
        assertThat(snapshot.cacheHit()).isFalse();
        assertThat(snapshot.returnedCount()).isEqualTo(returned);
        assertThat(snapshot.afterFilterCount()).isEqualTo(filtered);
        assertThat(snapshot.providerAttemptId()).isEqualTo(ATTEMPT_ID);
    }

    @ParameterizedTest
    @CsvSource({"401, AUTH_OR_CONFIG", "403, AUTH_OR_CONFIG", "402, CREDIT_EXHAUSTED",
            "429, RATE_LIMIT", "0, TIMEOUT_OR_BUDGET", "504, TIMEOUT_OR_BUDGET"})
    void projectsFailureAndOnlyObservedHttpStatus(int status, String reason) {
        var row = attempt("FAIL_SOFT", true, status);
        row.put("failureReason", reason);

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.outcome()).isEqualTo("FAIL_SOFT");
        assertThat(snapshot.failureReason()).isEqualTo(reason);
        assertThat(snapshot.providerReceiptObserved()).isEqualTo(status != 0);
        assertThat(snapshot.httpStatus()).isEqualTo(status != 0 ? status : null);
        assertThat(snapshot.providerAttemptId()).isEqualTo(ATTEMPT_ID);
    }

    @Test
    void preservesAnExplicitSkipWithoutInventingAnAttempt() {
        var row = attempt("SKIPPED", false, 0);
        row.put("failureReason", "AUTH_OR_CONFIG");

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.outcome()).isEqualTo("SKIPPED");
        assertThat(snapshot.failureReason()).isEqualTo("AUTH_OR_CONFIG");
        assertThat(snapshot.clientAttemptObserved()).isFalse();
        assertThat(snapshot.httpStatus()).isNull();
        assertThat(snapshot.providerAttemptId()).isNull();
    }

    @Test
    void projectsACacheHitWithoutAnHttpReceiptOrAttemptId() {
        var row = attempt("CACHE_HIT", false, 0);
        row.put("cacheHit", true);
        row.put("returnedCount", 2);

        var snapshot = onlySnapshot(ATTEMPTS, row);

        assertThat(snapshot.outcome()).isEqualTo("CACHE_HIT");
        assertThat(snapshot.cacheHit()).isTrue();
        assertThat(snapshot.returnedCount()).isEqualTo(2);
        assertThat(snapshot.httpStatus()).isNull();
        assertThat(snapshot.providerAttemptId()).isNull();
    }

    @Test
    void exaCanMaskAnotherProvidersFailure() {
        var row = attempt("FAIL_SOFT", true, 429);
        row.put("failureReason", "RATE_LIMIT");
        row.put("maskedBy", "exa");

        assertThat(onlySnapshot("web.brave.attempt.runs", row).maskedBy()).isEqualTo("exa");
    }

    @Test
    void normalizesLegacyCountsAndKeepsUnknownFilteredCountAbsent() {
        var row = attempt("NONE", true, 200);
        row.put("resultCount", 4);
        row.put("failureClass", "NONE");

        var snapshot = onlySnapshot(LEGACY, row);

        assertThat(snapshot.provider()).isEqualTo("exa");
        assertThat(snapshot.outcome()).isEqualTo("OK");
        assertThat(snapshot.failureReason()).isNull();
        assertThat(snapshot.httpStatus()).isEqualTo(200);
        assertThat(snapshot.providerAttemptId()).isEqualTo(ATTEMPT_ID);
        assertThat(snapshot.returnedCount()).isEqualTo(4);
        assertThat(snapshot.afterFilterCount()).isNull();

        row.put("outcome", "FILTER_ZERO");
        row.put("failureClass", "FILTER_ZERO");
        var filtered = onlySnapshot(LEGACY, row);
        assertThat(filtered.outcome()).isEqualTo("FILTER_ZERO");
        assertThat(filtered.returnedCount()).isEqualTo(4);
        assertThat(filtered.afterFilterCount()).isZero();
    }

    @Test
    void normalizesLegacyPreDispatchFailureClassToSkipped() {
        var row = attempt("AUTH_OR_CONFIG", false, 0);
        row.remove("outcome");
        row.put("failureClass", "AUTH_OR_CONFIG");
        row.put("resultCount", 0);

        var snapshot = onlySnapshot(LEGACY, row);

        assertThat(snapshot.outcome()).isEqualTo("SKIPPED");
        assertThat(snapshot.failureReason()).isEqualTo("AUTH_OR_CONFIG");
        assertThat(snapshot.returnedCount()).isZero();
        assertThat(snapshot.providerAttemptId()).isNull();
    }

    @Test
    void aPresentEmptyAttemptListSuppressesLegacyRows() {
        assertThat(snapshots(Map.of(ATTEMPTS, List.of(), LEGACY, List.of(attempt("NONE", true, 200))))).isEmpty();
    }

    @Test
    void excludesRowsWithMismatchedRequestOrSearchExecution() {
        var otherRequest = attempt("OK", true, 200);
        otherRequest.put("requestId", "test-request-2");
        var otherExecution = attempt("OK", true, 200);
        otherExecution.put("searchExecutionId", "hash:89abcdef0123");
        var rows = List.of(otherRequest, otherExecution, attempt("TRUE_ZERO", true, 200));

        for (String key : List.of(ATTEMPTS, LEGACY)) {
            assertThat(snapshots(Map.of(key, rows))).extracting(SearchProviderSnapshot::outcome)
                    .containsExactly("TRUE_ZERO");
        }
    }

    @Test
    void serializesOnlyRedactedReceiptFields() throws Exception {
        var row = attempt("FAIL_SOFT", true, 401);
        row.put("query", "synthetic private search");
        row.put("queryHash", "hash:aaaaaaaabbbb");
        row.put("apiKey", "synthetic-credential-value");
        row.put("providerAttemptId", "synthetic-credential-value");
        row.put("failureReason", "Authorization: Bearer synthetic-credential-value");
        row.put("maskedBy", "synthetic-credential-value");
        var objectMapper = new ObjectMapper();

        for (String key : List.of(ATTEMPTS, LEGACY)) {
            var snapshot = onlySnapshot(key, row);
            assertThat(snapshot.providerAttemptId()).isNull();
            assertThat(snapshot.maskedBy()).isNull();
            assertThat(objectMapper.writeValueAsString(snapshot))
                    .contains("\"provider\":\"exa\"", "\"httpStatus\":401")
                    .doesNotContain("synthetic private search", "synthetic-credential-value",
                            "Authorization", "apiKey", "query", REQUEST_ID, SEARCH_ID);
        }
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
