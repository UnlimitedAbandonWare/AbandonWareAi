package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.slf4j.MDC;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class OpenAiSearchPrefetchTraceFocusedTest {
    @ParameterizedTest
    @ValueSource(strings = {"OK", "NO_PROVIDER_CITATIONS", "CITATION_NORMALIZATION_REJECTED",
            "CITATION_ORIGIN_UNCONFIRMED", "CITATION_ORIGIN_ACCESS_BLOCKED", "CITATION_ORIGIN_BUDGET"})
    void keepsTheSameRunSearchReceiptAndExcludesForeignAndRawValues(String outcome) {
        int returned = "OK".equals(outcome) ? 1 : 0;
        int annotations = "NO_PROVIDER_CITATIONS".equals(outcome) ? 0 : 2;
        int parsed = outcome.startsWith("CITATION_ORIGIN_") ? 2 : returned;
        boolean normalizedFailure = "CITATION_NORMALIZATION_REJECTED".equals(outcome);
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        var run = registry.beginOrJoin(1L).context();
        var owner = AttachmentOwnerIdentity.forAdministrator("synthetic");
        var request = new ChatRequestDto();
        request.setSessionId(1L);
        request.bindVerifiedRequestOwner(owner);
        run.requireChatOAuth(owner.hash(), "synthetic");
        String requestId = "synthetic-openai-prefetch";
        String retrieval = "hash:aaaaaaaaaaaa";
        String runs = "web.openai.attempt.runs";
        MDC.put("x-request-id", requestId);
        try (var scope = ChatRunExecutionContext.bind(run)) {
            long now = System.currentTimeMillis();
            ChatWorkflowRequestTraceEnvelope.rehydrateRequestCorrelation(requestId);
            TraceStore.append(runs, Map.ofEntries(
                    Map.entry("provider", "openai"), Map.entry("model", "gpt-5.6-luna"),
                    Map.entry("receiptKind", "responses_web_search"), Map.entry("outcome", outcome),
                    Map.entry("requestId", TraceStore.searchCorrelation(TraceStore.context()).get("requestId")),
                    Map.entry("retrievalExecutionId", retrieval), Map.entry("searchExecutionId", "hash:bbbbbbbbbbbb"),
                    Map.entry("providerAttemptId", "hash:cccccccccccc"), Map.entry("requestCount", 1),
                    Map.entry("providerRequestIdHash", "hash:111111111111"),
                    Map.entry("providerResponseIdHash", "hash:222222222222"),
                    Map.entry("nativeModel", "gpt-5.6-luna-2026-11-30"),
                    Map.entry("failureReason", normalizedFailure ? "ANNOTATION_URL_REJECTED" : "untrusted_label"),
                    Map.entry("clientAttemptObserved", true), Map.entry("providerReceiptObserved", true),
                    Map.entry("nativeSearchCompleted", true), Map.entry("nativeSearchCalls", 1),
                    Map.entry("nativeSearchRequests", 1), Map.entry("nativeInputTokens", 8370),
                    Map.entry("resultCount", returned), Map.entry("rawSize", annotations),
                    Map.entry("parsedCount", parsed),
                    Map.entry("citationInvalidOffsetCount", normalizedFailure ? 1 : 0),
                    Map.entry("citationInvalidUrlCount", normalizedFailure ? 1 : 0),
                    Map.entry("citationMissingExcerptCount", 0),
                    Map.entry("rawQuery", "private-synthetic-query"), Map.entry("httpStatus", 200),
                    Map.entry("startedAtEpochMs", now - 10), Map.entry("finishedAtEpochMs", now)));
            TraceStore.putInternal("web.openai.sourceUrls", java.util.Set.of("https://example.com/public"));
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, now - 20, "hash:dddddddddddd");
            assertThat(ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request)).isNull();
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, now - 20, retrieval);
            var captured = ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request);
            assertThat(captured).isNotNull();
            TraceStore.clear();
            ChatWorkflowRequestTraceEnvelope.rehydrateRequestCorrelation(requestId);
            MDC.put("x-request-id", "foreign-synthetic-request");
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            assertThat(TraceStore.get(runs)).isNull();
            MDC.put("x-request-id", requestId);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            assertThat(TraceStore.get("web.openai.admitted")).isEqualTo(true);
            if (returned == 0) assertThat(TraceStore.get("web.openai.sourceUrls")).isNull();
            var receipt = AnswerExecutionTrace.capture(TraceStore.context(), "synthetic", true, 15);
            assertThat(receipt.searches()).singleElement().satisfies(row -> {
                assertThat(row).containsEntry("receiptKind", "responses_web_search")
                        .containsEntry("model", "gpt-5.6-luna").containsEntry("nativeSearchRequests", 1L)
                        .containsEntry("outcome", outcome).containsEntry("rawSize", (long) annotations)
                        .containsEntry("parsedCount", (long) parsed)
                        .containsEntry("resultCount", (long) returned)
                        .containsEntry("citationInvalidOffsetCount", normalizedFailure ? 1L : 0L)
                        .containsEntry("citationInvalidUrlCount", normalizedFailure ? 1L : 0L)
                        .containsEntry("citationMissingExcerptCount", 0L)
                        .containsEntry("nativeInputTokens", 8370L).containsEntry("httpStatus", 200L);
                assertThat(row).containsEntry("providerRequestIdHash", "hash:111111111111")
                        .containsEntry("providerResponseIdHash", "hash:222222222222")
                        .containsEntry("nativeModel", "gpt-5.6-luna-2026-11-30");
                if (normalizedFailure) assertThat(row).containsEntry("failureReason", "ANNOTATION_URL_REJECTED");
                else assertThat(row).doesNotContainKey("failureReason");
                assertThat(row).doesNotContainKey("rawQuery");
            });
            assertThat(AnswerExecutionTrace.decode(receipt.encode()).searches()).isEqualTo(receipt.searches());
        } finally {
            TraceStore.clear();
            MDC.remove("x-request-id");
        }
    }
}

