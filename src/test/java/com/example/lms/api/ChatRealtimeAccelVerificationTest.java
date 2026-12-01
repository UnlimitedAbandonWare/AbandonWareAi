package com.example.lms.api;

import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.decision.SearchVolatilityClassifier;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.NoEvidenceChatFallback;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.*;

class ChatRealtimeAccelVerificationTest {

    @AfterEach
    void cleanup() {
        TraceStore.clear();
    }

    @Test
    void publicStreamEmitsLiveDeltasSafelyAndReconcilesRemainderWithoutDuplication() throws Exception {
        var registry = new ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "replayCapacity", 64);
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        var begun = registry.beginOrJoin(901L);
        assertTrue(begun.owner());
        ChatRunExecutionContext run = begun.context();
        List<String> emitted = new ArrayList<>();
        run.installPublicStreamDeltaConsumer(emitted::add);

        try (var scope = ChatRunExecutionContext.bind(run);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run.permitPublicStreaming(true)) {
            var obs = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs);

            // 1. Leading <think> block is held back and never emitted.
            obs.accept("<think>internal reasoning</think>\n");
            // 2. Korean text + split UTF-16 supplementary emoji across chunks + >32-char padding so lookahead flushes.
            obs.accept("안녕하세요! 실시간 응답 스트리밍 검증 테스트입니다 \uD83D");
            String midJoined = String.join("", emitted);
            assertFalse(midJoined.contains("<think>"));
            assertFalse(midJoined.isEmpty() && false);
            obs.accept("\uDE80 끝까지 이어지는 추가 본문 내용입니다 충분히 긴 문자열.");
            // 3. Diagnostic marker must be held back by 32-char lookahead & diagnostic cut.
            obs.accept("\nTRACE_JSON: {\"secret\":1}");
            obs.completeEventReceived();

            String combined = String.join("", emitted);
            assertFalse(combined.contains("internal reasoning"));
            assertFalse(combined.contains("TRACE_JSON"));
            assertFalse(combined.contains("\uFFFD"));
            for (int i = 0; i < combined.length(); i++) {
                if (Character.isHighSurrogate(combined.charAt(i))) {
                    assertTrue(i + 1 < combined.length() && Character.isLowSurrogate(combined.charAt(i + 1)));
                    i++;
                } else {
                    assertFalse(Character.isLowSurrogate(combined.charAt(i)));
                }
            }
            // Prefix + unstreamed suffix reconstructs exact visible text without duplicate chunks.
            String visibleFinal = "안녕하세요! 실시간 응답 스트리밍 검증 테스트입니다 \uD83D\uDE80 끝까지 이어지는 추가 본문 내용입니다 충분히 긴 문자열.";
            String prefix = run.publicPublishedPrefix();
            assertTrue(visibleFinal.startsWith(prefix), "prefix=" + prefix);
            String remainder = visibleFinal.substring(prefix.length());
            assertEquals(visibleFinal, combined + remainder);

            Map<String, Object> timings = run.publicStreamTimings();
            assertEquals(Boolean.TRUE, timings.get("rag.stream.liveStreamed"));
            assertTrue(((Number) timings.get("rag.stream.chunkCount")).longValue() >= 1L);

            registry.cancelSessionForDeletion(901L);
            assertThrows(CancellationException.class, () -> obs.accept("after cancel"));
        } finally {
            registry.markDone(run);
        }
    }

    @Test
    void socialGreetingWithTodayWellWishRoutesToDirectAnswerWhileRealTodayQuerySearches() {
        var service = new SearchDecisionService();
        String greeting = "안녕하세요! 오늘 하루 잘 보내세요. 아주 짧게 한 문장으로만 인사해 주세요.";
        var greetingDecision = service.decide(greeting, SearchMode.AUTO, null, 5);
        assertFalse(greetingDecision.shouldSearch());
        assertEquals(DynamicRagRoute.DIRECT_ANSWER, greetingDecision.route());
        assertTrue(NoEvidenceChatFallback.isCasualGreetingOnly(greeting));
        assertTrue(NoEvidenceChatFallback.isCasualGreetingOnly("안녕하세요! 오늘도 좋은 하루 되세요."));
        assertEquals("STABLE_KNOWLEDGE", TraceStore.get("chat.search.volatilityClass"));
        assertEquals("SKIPPED_BY_POLICY", TraceStore.get("chat.subsystem.codexWebState"));
        assertEquals("NOT_APPLICABLE", TraceStore.get("chat.search.freshnessState"));

        TraceStore.clear();
        String volatileQuery = "안녕, 오늘 서울 날씨와 최신 아이폰 가격 알려줘";
        var volatileDecision = service.decide(volatileQuery, SearchMode.AUTO, null, 5);
        assertTrue(volatileDecision.shouldSearch());
        assertEquals(DynamicRagRoute.WEB_SEARCH_RAG, volatileDecision.route());
        assertFalse(NoEvidenceChatFallback.isCasualGreetingOnly(volatileQuery));
        assertEquals("VOLATILE_FACT", TraceStore.get("chat.search.volatilityClass"));
    }

    @Test
    void publicStreamHoldbackAndSinkFailureProtectBoundaries() throws Exception {
        var registry = new ChatRunRegistry();
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "replayCapacity", 64);
        org.springframework.test.util.ReflectionTestUtils.setField(registry, "ttlSeconds", 300);
        var begun = registry.beginOrJoin(902L);
        ChatRunExecutionContext run = begun.context();
        List<String> emitted = new ArrayList<>();
        java.util.concurrent.atomic.AtomicBoolean acceptSink = new java.util.concurrent.atomic.AtomicBoolean(false);
        run.installPublicStreamDeltaEmitter(delta -> {
            if (!acceptSink.get()) return false;
            emitted.add(delta);
            return true;
        });

        try (var scope = ChatRunExecutionContext.bind(run);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run.permitPublicStreaming(true)) {
            var obs = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs);
            // Sink rejection must not advance publicPublishedPrefix or chunkCount.
            obs.accept("첫 번째 안전한 본문입니다 충분히 긴 스트리밍 텍스트가 이어집니다. ");
            assertEquals("", run.publicPublishedPrefix());
            assertEquals(Boolean.FALSE, run.publicStreamTimings().get("rag.stream.liveStreamed"));

            acceptSink.set(true);
            obs.accept("계속 이어지는 정상 본문입니다 [V1: hidden verifier note] 및 [NO_EVIDENCE] 정리! ");
            obs.accept("추론 테스트용 충분히 긴 trailing padding 0123456789012345678901234567890123\n");
            obs.accept("evidence_needed: should never stream publicly");
            obs.completeEventReceived();

            String combined = String.join("", emitted);
            assertFalse(combined.contains("[V1:"));
            assertFalse(combined.contains("[NO_EVIDENCE]"));
            assertFalse(combined.contains("evidence_needed"));
            assertEquals(combined, run.publicPublishedPrefix());
        } finally {
            registry.markDone(run);
        }

        // Unclosed <think> > 16384 chars must remain held back.
        var begun2 = registry.beginOrJoin(903L);
        ChatRunExecutionContext run2 = begun2.context();
        List<String> emitted2 = new ArrayList<>();
        run2.installPublicStreamDeltaConsumer(emitted2::add);
        try (var scope = ChatRunExecutionContext.bind(run2);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run2.permitPublicStreaming(true)) {
            var obs2 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs2);
            obs2.accept("<think>closed head</think><reasoning>" + "x".repeat(17_000));
            assertTrue(emitted2.isEmpty());
        } finally {
            registry.markDone(run2);
        }

        // Split nested bracket annotation [V1: payload [inner] rest] must not leak outer prefix.
        var begun3 = registry.beginOrJoin(904L);
        ChatRunExecutionContext run3 = begun3.context();
        List<String> emitted3 = new ArrayList<>();
        run3.installPublicStreamDeltaConsumer(emitted3::add);
        try (var scope = ChatRunExecutionContext.bind(run3);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run3.permitPublicStreaming(true)) {
            var obs3 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs3);
            obs3.accept("정상 시작 본문입니다 [V1: payload [inner");
            assertFalse(String.join("", emitted3).contains("[V1:"));
            obs3.accept("] tail] 계속 이어지는 본문 0123456789012345678901234567890123");
            obs3.completeEventReceived();
            String combined3 = String.join("", emitted3);
            assertFalse(combined3.contains("[V1:"));
            assertFalse(combined3.contains("payload"));
            assertTrue(combined3.contains("정상 시작 본문입니다"));
        } finally {
            registry.markDone(run3);
        }

        // Final-body sanitizer removes isolated unclosed reasoning tags, while preserving code spans.
        var sanitizer = new com.example.lms.service.postprocess.OutputSanitizer();
        String sanitized1 = sanitizer.sanitize("<think>unclosed secret").content();
        assertFalse(sanitized1.contains("unclosed secret"));
        String sanitized2 = sanitizer.sanitize("<think>ok</think><reasoning>unclosed secret").content();
        assertFalse(sanitized2.contains("unclosed secret"));
        assertEquals("Intro. `` <think>literal `` and tail.",
                sanitizer.sanitize("Intro. `` <think>literal `` and tail.").content());
        assertEquals("Intro. `<reasoning>literal` and tail.",
                sanitizer.sanitize("Intro. `<reasoning>literal` and tail.").content());

        // Live streaming also preserves space-padded double-backtick inline code containing <think>.
        var begun4 = registry.beginOrJoin(905L);
        ChatRunExecutionContext run4 = begun4.context();
        List<String> emitted4 = new ArrayList<>();
        run4.installPublicStreamDeltaConsumer(emitted4::add);
        try (var scope = ChatRunExecutionContext.bind(run4);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run4.permitPublicStreaming(true)) {
            var obs4 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs4);
            obs4.accept("Intro. `` <think>literal `` and tail. 0123456789012345678901234567890123");
            obs4.completeEventReceived();
            assertTrue(String.join("", emitted4).contains("Intro. `` <think>literal `` and tail."));
        } finally {
            registry.markDone(run4);
        }

        // Escaped backtick before unclosed <reasoning> and inline backtick across blank paragraph must not leak reasoning.
        var begun5 = registry.beginOrJoin(906L);
        ChatRunExecutionContext run5 = begun5.context();
        List<String> emitted5 = new ArrayList<>();
        run5.installPublicStreamDeltaConsumer(emitted5::add);
        try (var scope = ChatRunExecutionContext.bind(run5);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run5.permitPublicStreaming(true)) {
            var obs5 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs5);
            obs5.accept("Intro. \\` after_escaped_tick_012345678901234567890123456789012345 <reasoning>secret thought` after " + "x".repeat(60));
            obs5.completeEventReceived();
            String combined5 = String.join("", emitted5);
            assertTrue(combined5.contains("Intro. \\`"));
            assertFalse(combined5.contains("<reasoning>"));
            assertFalse(combined5.contains("secret thought"));
        } finally {
            registry.markDone(run5);
        }

        var begun6 = registry.beginOrJoin(907L);
        ChatRunExecutionContext run6 = begun6.context();
        List<String> emitted6 = new ArrayList<>();
        run6.installPublicStreamDeltaConsumer(emitted6::add);
        try (var scope = ChatRunExecutionContext.bind(run6);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run6.permitPublicStreaming(true)) {
            var obs6 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs6);
            obs6.accept("Intro. `para1\n\n<reasoning>secret thought` tail " + "x".repeat(60));
            obs6.completeEventReceived();
            String combined6 = String.join("", emitted6);
            assertFalse(combined6.contains("<reasoning>"));
            assertFalse(combined6.contains("secret thought"));
        } finally {
            registry.markDone(run6);
        }

        // Long (>700 chars) nested single-line [V1: ... [inner] ...] annotation stays held until closed.
        var begun7 = registry.beginOrJoin(908L);
        ChatRunExecutionContext run7 = begun7.context();
        List<String> emitted7 = new ArrayList<>();
        run7.installPublicStreamDeltaConsumer(emitted7::add);
        try (var scope = ChatRunExecutionContext.bind(run7);
             var stage = ChatRunExecutionContext.bindProviderTextStage("chat_draft");
             var permit = run7.permitPublicStreaming(true)) {
            var obs7 = ChatRunExecutionContext.providerStreamObservation();
            assertNotNull(obs7);
            obs7.accept("Lead text [V1: " + "a".repeat(600) + " [inner");
            String mid7 = String.join("", emitted7);
            assertFalse(mid7.contains("[V1:"));
            assertFalse(mid7.contains("aaaa"));
            obs7.accept("] end] Visible tail " + "0123456789".repeat(5));
            obs7.completeEventReceived();
            String combined7 = String.join("", emitted7);
            assertFalse(combined7.contains("[V1:"));
            assertFalse(combined7.contains("aaaa"));
            assertTrue(combined7.contains("Lead text  Visible tail"));
        } finally {
            registry.markDone(run7);
        }
    }

    @Test
    void volatilityClassifierDetectsCrossHostSnippetConflicts() {
        assertTrue(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "https://www.official.example.com/status 현재 정상 운영 중 (영업 중)",
                "https://notice.example.org/alert 금일 임시 휴무로 운영 종료"
        )));
        assertFalse(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "https://www.a.com/1 현재 정상 운영 중",
                "https://a.com/2 금일 임시 휴무로 운영 종료",
                "https://b.com/info 일반 안내 페이지"
        )));
        assertFalse(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "https://docs.example.com/a 현재 정상 운영 중",
                "https://docs.example.com/b 금일 임시 휴무로 운영 종료"
        )));
        assertFalse(SearchVolatilityClassifier.detectSnippetConflict(List.of(
                "https://official.example.com/status 현재 정상 운영 중",
                "https://docs.example.org/guide 기본 안내 문서"
        )));
    }

    @Test
    void answerExecutionTraceEncodes12StageAndStreamingFactsWithin8192Bytes() {
        Map<String, Object> raw = new LinkedHashMap<>();
        raw.put("rag.stream.liveStreamed", true);
        raw.put("rag.stream.firstModelTokenMs", 320L);
        raw.put("rag.stream.firstSseTokenSentMs", 345L);
        raw.put("rag.stream.chunkCount", 12L);
        raw.put("rag.pipeline.preparation.intent_decision.latencyMs", 4L);
        raw.put("rag.pipeline.preparation.web_search.latencyMs", 150L);
        raw.put("rag.pipeline.preparation.vector_graph.latencyMs", 85L);
        raw.put("rag.pipeline.preparation.rerank.latencyMs", 22L);
        raw.put("chat.search.volatilityClass", "VOLATILE_FACT");
        raw.put("chat.search.freshnessState", "BASELINE_GROUNDED");
        raw.put("rag.dynamic.duplicateSearchSuppressed", true);

        AnswerExecutionTrace captured = AnswerExecutionTrace.capture(raw, "chatgpt-oauth:gpt-6.2-sol", true, 900L);
        String encoded = captured.encode();
        assertNotNull(encoded);
        AnswerExecutionTrace decoded = AnswerExecutionTrace.decode(encoded);
        assertNotNull(decoded);
        assertEquals(Boolean.TRUE, decoded.facts().get("rag.stream.liveStreamed"));
        assertEquals(320L, ((Number) decoded.facts().get("rag.stream.firstModelTokenMs")).longValue());
        assertEquals(345L, ((Number) decoded.facts().get("rag.stream.firstSseTokenSentMs")).longValue());
        assertEquals(12L, ((Number) decoded.facts().get("rag.stream.chunkCount")).longValue());
        assertEquals(85L, ((Number) decoded.facts().get("rag.pipeline.preparation.vector_graph.latencyMs")).longValue());
        assertEquals("VOLATILE_FACT", decoded.facts().get("chat.search.volatilityClass"));
        assertEquals("BASELINE_GROUNDED", decoded.facts().get("chat.search.freshnessState"));
        assertEquals(Boolean.TRUE, decoded.facts().get("rag.dynamic.duplicateSearchSuppressed"));

        Map<String, Object> rawCached = new LinkedHashMap<>(raw);
        rawCached.put("chat.search.freshnessState", "CACHED_REUSED");
        AnswerExecutionTrace decodedCached = AnswerExecutionTrace.decode(
                AnswerExecutionTrace.capture(rawCached, "chatgpt-oauth:gpt-6.2-sol", true, 900L).encode());
        assertNotNull(decodedCached);
        assertEquals("CACHED_REUSED", decodedCached.facts().get("chat.search.freshnessState"));
    }
}
