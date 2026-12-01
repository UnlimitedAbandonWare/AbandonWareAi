package com.example.lms.service;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class CodexSearchTraceTest {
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
