package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.test.util.ReflectionTestUtils;
import reactor.core.publisher.Sinks;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

class ChatTraceSseDeliveryTest {
    private static final int CLIENT_LIMIT = 131_072;
    private final ObjectMapper mapper = new ObjectMapper();
    private final ChatStreamEvent.TraceSignal upstream = new ChatStreamEvent.TraceSignal(
            "hash:1234567890ab", null, null, 7, "TIMEOUT", "budget_exhausted", Map.of("search", 2));

    @Test
    void measuresEscapedKoreanAndEmojiAndKeepsTheOwnedTracePointer() throws Exception {
        String html = "<details>" + "가나다😀\"".repeat(9_000) + "</details>";
        var pipeline = ChatStreamSignalBuilder.buildPipelineSnapshot(Map.of("plan.id", "trace-test"),
                null, 42L, upstream);

        var frame = ChatApiController.prepareTraceFrame(mapper, html,
                upstream.withDetail("observed", null), pipeline, false);

        assertTrue(html.length() < 60_000);
        assertTrue(frame.originalUtf8Bytes() > CLIENT_LIMIT);
        assertEquals(frame.frameUtf8Bytes(), mapper.writeValueAsBytes(frame.event()).length);
        assertTrue(frame.frameUtf8Bytes() <= CLIENT_LIMIT);
        assertNull(frame.event().html());
        assertEquals(42L, frame.event().pipelineSnapshot().traceTurnId());
        assertEquals("summary_only", frame.event().traceSignal().detailStatus());
        assertEquals("sse_utf8_limit", frame.event().traceSignal().detailReason());
        assertEquals("TIMEOUT", frame.event().traceSignal().failureClass());
    }

    @Test
    void exactLimitPreservesMarkupAndOneExtraByteSelectsSummary() throws Exception {
        var signal = upstream.withDetail("observed", null);
        int overhead = mapper.writeValueAsBytes(ChatStreamEvent.trace("", signal)).length;
        String atLimit = "a".repeat(CLIENT_LIMIT - overhead);

        var exact = ChatApiController.prepareTraceFrame(mapper, atLimit, signal, null, false);
        var above = ChatApiController.prepareTraceFrame(mapper, atLimit + "a", signal, null, false);

        assertEquals(CLIENT_LIMIT, exact.frameUtf8Bytes());
        assertEquals(atLimit, exact.event().html());
        assertEquals(CLIENT_LIMIT + 1, above.originalUtf8Bytes());
        assertNull(above.event().html());
        assertTrue(above.frameUtf8Bytes() <= CLIENT_LIMIT);
    }

    @Test
    void oversizedPreviewDoesNotBecomeAnAuthoritativeFinalTrace() throws Exception {
        var frame = ChatApiController.prepareTraceFrame(mapper, "가😀".repeat(32_000), upstream, null, true);
        assertTrue(frame.originalUtf8Bytes() > CLIENT_LIMIT);
        assertNull(frame.event());
        assertEquals(0, frame.frameUtf8Bytes());
    }

    @Test
    void rawDetailStateDistinguishesProviderAttemptsFromPolicyAndUnknown() {
        var bound = receipt("request", true, false);
        var unrelated = receipt("unknown", true, false);
        var cached = receipt("request", true, true);
        assertEquals("observed", detail(true, true, null).detailStatus());
        assertEquals("raw_detail_unavailable", detail(false, true, unrelated).detailReason());
        assertEquals("raw_detail_unavailable", detail(false, true, cached).detailReason());
        assertEquals("not_requested", detail(false, false, null).detailStatus());
        assertEquals("raw_search_detail_unavailable", detail(false, false, bound).detailReason());
        assertEquals("detail_render_failed",
                ChatApiController.traceDetailSignal(upstream, false, true, true, bound).detailReason());
    }

    @Test
    void keepsProvisionalAndFinalFramesSingleAndPreservesRejectionAfterClose() {
        Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink = Sinks.many().unicast().onBackpressureBuffer();
        var delivered = new java.util.ArrayList<ServerSentEvent<ChatStreamEvent>>();
        sink.asFlux().subscribe(delivered::add);
        var event = ChatStreamEvent.trace("<details>safe</details>", upstream);
        ChatRunExecutionContext cancelled = mock(ChatRunExecutionContext.class);

        assertEquals(Sinks.EmitResult.FAIL_CANCELLED, emit(sink, cancelled, event));
        assertEquals(Sinks.EmitResult.OK, emit(sink, null, event));
        assertEquals(Sinks.EmitResult.OK, sink.tryEmitComplete());
        assertEquals(Sinks.EmitResult.FAIL_TERMINATED, emit(sink, null, event));
        assertEquals(1, delivered.size());
        assertEquals("trace", delivered.get(0).event());
    }

    @Test
    void subscriberBoundaryStripsMarkupAndOnlySerializesAllowlistedDetailValues() throws Exception {
        var raw = upstream.withDetail("observed", "synthetic-unallowlisted-value");
        var event = ServerSentEvent.builder(ChatStreamEvent.trace("<details>private detail</details>", raw)).build();
        var publicFrame = ChatApiController.projectTraceForSubscriber(event, false);
        assertNotNull(ChatApiController.projectTraceForSubscriber(event, true).data().html());
        assertNull(publicFrame.data().html());
        String json = mapper.writeValueAsString(publicFrame.data());
        assertTrue(json.contains("\"detailStatus\":\"observed\""));
        assertFalse(json.contains("detailReason"));
        assertFalse(json.contains("private detail"));
    }

    private ChatStreamEvent.TraceSignal detail(boolean raw, boolean allowed, AnswerExecutionTrace trace) {
        return ChatApiController.traceDetailSignal(upstream, raw, allowed, false, trace);
    }

    private static AnswerExecutionTrace receipt(String binding, boolean attempt, boolean cache) {
        return new AnswerExecutionTrace(Map.of(), List.of(), List.of(Map.of("receiptBinding", binding,
                "provider", "brave", "clientAttemptObserved", attempt, "cacheHit", cache)), List.of(), List.of());
    }

    private static Sinks.EmitResult emit(Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink,
            ChatRunExecutionContext context, ChatStreamEvent event) {
        return ReflectionTestUtils.invokeMethod(ChatApiController.class, "emitStampedSse", sink, context, event, true);
    }
}
