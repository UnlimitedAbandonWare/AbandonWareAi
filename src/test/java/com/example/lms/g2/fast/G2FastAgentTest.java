package com.example.lms.g2.fast;

import com.example.lms.g2.agent.cli.BackendFailure;
import com.example.lms.g2.agent.cli.G2CliBackend;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class G2FastAgentTest {

    private static LocalModelClient unavailableLocal() {
        return LocalModelClient.disabled("test_unavailable");
    }

    private static FallbackLlmClient fixedFallback(String content, AtomicInteger calls) {
        return new FallbackLlmClient() {
            @Override public String answer(String question, Duration budget) {
                calls.incrementAndGet();
                return content;
            }
            @Override public String modelName() { return "stub-large-llm"; }
        };
    }

    private static FastPathRouter router(LocalModelClient local, FallbackLlmClient fallback) {
        return new FastPathRouter(new FastPathCache(64, Duration.ofMinutes(5)), local,
                fallback, FastPathRouter.Config.defaults());
    }

    private static G2CliBackend.Turn turn(String question) {
        return new G2CliBackend.Turn("s1", question, List.of(), "", false);
    }

    @Test
    void registrationIdAndProbeAreStable() {
        var agent = new G2FastAgent(router(unavailableLocal(),
                fixedFallback("답변", new AtomicInteger())), true);
        assertEquals("g2-fast-agent", agent.id());
        assertTrue(agent.probe().available());
        assertFalse(agent.probe().detail().isBlank());
    }

    @Test
    void cacheHitSkipsLocalAndFallback() throws Exception {
        AtomicInteger fallbackCalls = new AtomicInteger();
        var cache = new FastPathCache(64, Duration.ofMinutes(5));
        cache.put("질문 있습니다", new FastPathCache.Entry("캐시 답변", "cached"));
        var agent = new G2FastAgent(new FastPathRouter(cache, unavailableLocal(),
                fixedFallback("새 답변", fallbackCalls), FastPathRouter.Config.defaults()), true);
        G2FastResult r = agent.handle("질문 있습니다");
        assertEquals(G2FastResult.Route.CACHE, r.route());
        assertEquals("캐시 답변", r.content());
        assertEquals(0, fallbackCalls.get());
        var answer = agent.answer(turn("질문 있습니다"), Duration.ofSeconds(5));
        assertEquals("캐시 답변", answer.content());
        assertEquals("g2-fast-agent", answer.backendId());
        assertEquals(0, fallbackCalls.get());
    }

    @Test
    void precomputedGreetingNeverCallsModels() throws Exception {
        AtomicInteger fallbackCalls = new AtomicInteger();
        AtomicBoolean localTried = new AtomicBoolean();
        LocalModelClient local = new LocalModelClient() {
            @Override public boolean available() { localTried.set(true); return true; }
            @Override public Reply generate(String p, Duration b, G2FastResult.TokenSink s) {
                return new Reply("local", "m", 10L);
            }
        };
        var agent = new G2FastAgent(router(local, fixedFallback("x", fallbackCalls)), true);
        G2FastResult r = agent.handle("안녕하세요");
        assertEquals(G2FastResult.Route.PRECOMPUTED, r.route());
        assertFalse(r.content().isBlank());
        assertEquals(0, fallbackCalls.get());
        assertFalse(localTried.get());
    }

    @Test
    void localUnavailableFallsBackToLargeLlm() throws Exception {
        AtomicInteger fallbackCalls = new AtomicInteger();
        var agent = new G2FastAgent(router(unavailableLocal(),
                fixedFallback("대형 모델 답변입니다.", fallbackCalls)), true);
        G2FastResult r = agent.handle("서울 지하철 막차 시간을 알려줘");
        assertEquals(G2FastResult.Route.FALLBACK_LLM, r.route());
        assertEquals("대형 모델 답변입니다.", r.content());
        assertEquals(1, fallbackCalls.get());
        // A repeated identical question must hit the cache, not the LLM again.
        G2FastResult second = agent.handle("서울 지하철 막차 시간을 알려줘");
        assertEquals(G2FastResult.Route.CACHE, second.route());
        assertEquals(1, fallbackCalls.get());
    }

    @Test
    void localModelStreamsTokensAndWins() throws Exception {
        AtomicInteger fallbackCalls = new AtomicInteger();
        List<String> chunks = new java.util.ArrayList<>();
        LocalModelClient local = new LocalModelClient() {
            @Override public boolean available() { return true; }
            @Override public Reply generate(String prompt, Duration budget,
                    G2FastResult.TokenSink sink) {
                sink.onToken("첫 ");
                sink.onToken("토큰");
                return new Reply("첫 토큰 답변", "qwen-mini", 42L);
            }
        };
        var agent = new G2FastAgent(router(local, fixedFallback("x", fallbackCalls)), true);
        G2FastResult r = agent.handle("오늘 저녁 메뉴 추천해줘", chunks::add);
        assertEquals(G2FastResult.Route.LOCAL_MODEL, r.route());
        assertEquals("첫 토큰 답변", r.content());
        assertEquals(42L, r.firstTokenMs());
        assertEquals(List.of("첫 ", "토큰"), chunks);
        assertEquals(0, fallbackCalls.get());
    }

    @Test
    void allStagesFailDegradesInsteadOfThrowing() {
        FallbackLlmClient deadFallback = new FallbackLlmClient() {
            @Override public String answer(String q, Duration b) { return null; }
            @Override public String modelName() { return "dead"; }
        };
        var agent = new G2FastAgent(router(unavailableLocal(), deadFallback), true);
        G2FastResult r = agent.handle("복잡한 질문 하나 드립니다");
        assertEquals(G2FastResult.Route.DEGRADED, r.route());
        assertFalse(r.content().isBlank());
        assertNotNull(r.fallbackReason());
        assertFalse("none".equals(r.fallbackReason()));
    }

    @Test
    void cliAnswerConvertsDegradedToBackendFailure() {
        FallbackLlmClient deadFallback = new FallbackLlmClient() {
            @Override public String answer(String q, Duration b) { return null; }
            @Override public String modelName() { return "dead"; }
        };
        var agent = new G2FastAgent(router(unavailableLocal(), deadFallback), true);
        BackendFailure failure = assertThrows(BackendFailure.class,
                () -> agent.answer(turn("복잡한 질문 하나 드립니다"), Duration.ofSeconds(3)));
        assertEquals(BackendFailure.Kind.UNAVAILABLE, failure.kind());
    }

    @Test
    void disabledAgentReportsUnavailable() {
        var agent = new G2FastAgent(router(unavailableLocal(),
                fixedFallback("x", new AtomicInteger())), false);
        assertFalse(agent.probe().available());
        assertEquals(G2FastResult.Route.DEGRADED, agent.handle("질문").route());
        BackendFailure failure = assertThrows(BackendFailure.class,
                () -> agent.answer(turn("질문"), Duration.ofSeconds(1)));
        assertEquals(BackendFailure.Kind.UNAVAILABLE, failure.kind());
    }

    @Test
    void emptyInputIsDegradedNotThrown() {
        var agent = new G2FastAgent(router(unavailableLocal(),
                fixedFallback("x", new AtomicInteger())), true);
        assertEquals(G2FastResult.Route.DEGRADED, agent.handle("   ").route());
        assertThrows(BackendFailure.class, () -> agent.answer(turn(""), Duration.ofSeconds(1)));
    }
}
