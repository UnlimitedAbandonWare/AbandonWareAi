package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class CodexSearchTraceTest {
    @Test
    void prefetchMergeRejectsForeignRowsAndPreservesDistinctSameRequestAttempts() {
        var registry = new ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        var run = registry.beginOrJoin(1L).context();
        var owner = AttachmentOwnerIdentity.forAdministrator("synthetic");
        var request = ChatRequestDto.builder().sessionId(1L).build();
        request.bindVerifiedRequestOwner(owner);
        var foreign = ChatRequestDto.builder().sessionId(1L).build();
        foreign.bindVerifiedRequestOwner(AttachmentOwnerIdentity.forAdministrator("different-owner"));
        String key = "web.naver.filter.runs";
        String retrieval = "hash:aaaaaaaaaaaa";
        String search = "hash:bbbbbbbbbbbb";
        String attempt = "hash:cccccccccccc";
        MDC.put("x-request-id", "synthetic-request");
        try (var scope = ChatRunExecutionContext.bind(run)) {
            ChatWorkflowRequestTraceEnvelope.rehydrateRequestCorrelation("synthetic-request");
            String requestHash = (String) TraceStore.get("requestId");
            var captured = attempt(requestHash, retrieval, search, attempt);
            var stale = attempt("hash:ffffffffffff", retrieval, search, attempt);
            var otherRetrieval = attempt(requestHash, "hash:dddddddddddd", search, attempt);
            var otherSearch = attempt(requestHash, retrieval, "hash:eeeeeeeeeeee", attempt);
            var otherAttempt = attempt(requestHash, retrieval, search, "hash:111111111111");
            var existing = List.of(stale, otherRetrieval, otherSearch, otherAttempt);
            TraceStore.put(key, existing);
            var envelope = new ChatWorkflowRequestTraceEnvelope.ControllerPrefetch(run, owner.hash(),
                    requestHash, requestHash, Map.of(key, List.of(captured)), Map.of(), Map.of());

            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(foreign, envelope);
            assertThat(TraceStore.get(key)).isEqualTo(existing);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, envelope);
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, envelope);

            assertThat(TraceStore.get(key)).isEqualTo(List.of(otherRetrieval, otherSearch, otherAttempt, captured));
        } finally {
            TraceStore.clear();
            MDC.remove("x-request-id");
            org.springframework.test.util.ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    private static Map<String, Object> attempt(String request, String retrieval, String search, String attempt) {
        return Map.of("provider", "naver", "requestId", request, "retrievalExecutionId", retrieval,
                "searchExecutionId", search, "providerAttemptId", attempt);
    }

    @Test
    void bindsNativeReceiptToExactPrefetchAndRestoresASecretFreeAnswerTrace() {
        var registry = new ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        var run = registry.beginOrJoin(1L).context();
        var owner = AttachmentOwnerIdentity.forAdministrator("synthetic");
        var request = new ChatRequestDto();
        request.setSessionId(1L);
        request.bindVerifiedRequestOwner(owner);
        run.requireChatOAuth(owner.hash(), "synthetic");
        run.allowCodexSearch(code -> { });
        MDC.put("x-request-id", "synthetic-request");
        long now = System.currentTimeMillis();
        String retrieval = "hash:aaaaaaaaaaaa";
        try (var scope = ChatRunExecutionContext.bind(run)) {
            ChatWorkflowRequestTraceEnvelope.rehydrateRequestCorrelation("synthetic-request");
            TraceStore.append("web.codex.runs", Map.ofEntries(
                    Map.entry("provider", "codex_auth"), Map.entry("nativeMode", "live"),
                    Map.entry("outcome", "ok"), Map.entry("requestCount", 1),
                    Map.entry("nativeSearchCompleted", true), Map.entry("retrievalExecutionId", retrieval),
                    Map.entry("searchExecutionId", "hash:bbbbbbbbbbbb"),
                    Map.entry("providerAttemptId", "hash:cccccccccccc"),
                    Map.entry("startedAtEpochMs", now - 10), Map.entry("finishedAtEpochMs", now),
                    Map.entry("contributionCount", 1), Map.entry("delegationReason", "conflicting_evidence"),
                    Map.entry("httpStatus", 200),
                    Map.entry("rawQuery", "private-query"), Map.entry("summary", "private-summary")));
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, now - 20, "hash:dddddddddddd");
            assertThat(ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request)).isNull();
            ChatWorkflowRequestTraceEnvelope.captureControllerPrefetch(request, now - 20, retrieval);
            var captured = ChatWorkflowRequestTraceEnvelope.takeControllerPrefetch(request);
            assertThat(captured).isNotNull();
            TraceStore.clear();
            ChatWorkflowRequestTraceEnvelope.rehydrateRequestCorrelation("synthetic-request");
            MDC.put("x-request-id", "foreign-request");
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            assertThat(TraceStore.get("web.codex.runs")).isNull();
            MDC.put("x-request-id", "synthetic-request");
            ChatWorkflowRequestTraceEnvelope.restoreControllerPrefetch(request, captured);
            var receipt = AnswerExecutionTrace.capture(TraceStore.context(), "synthetic", true, 15);
            assertThat(receipt.searches()).singleElement().satisfies(row -> {
                assertThat(row).containsEntry("provider", "codex_auth")
                        .containsEntry("nativeSearchCompleted", true).containsEntry("contributionCount", 1L)
                        .containsEntry("delegationReason", "conflicting_evidence");
                assertThat(row).doesNotContainKeys("rawQuery", "summary", "httpStatus");
            });
            assertThat(AnswerExecutionTrace.decode(receipt.encode()).searches()).isEqualTo(receipt.searches());
        } finally {
            TraceStore.clear();
            MDC.remove("x-request-id");
        }
    }
}
