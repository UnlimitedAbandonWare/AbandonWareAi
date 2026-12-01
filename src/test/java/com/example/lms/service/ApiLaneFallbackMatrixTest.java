package com.example.lms.service;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.mock;

import ai.abandonware.nova.orch.aop.LlmRouterAspect;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.prompt.QueryKeywordPromptBuilder;
import com.example.lms.search.KeywordSelectionService;
import com.example.lms.search.terms.SelectedTerms;
import com.example.lms.service.disambiguation.QueryDisambiguationService;
import com.example.lms.service.llm.LlmClient;
import com.example.lms.service.rag.SelfAskWebSearchRetriever;
import com.example.lms.service.rag.query.QueryAnalysisResult;
import com.example.lms.service.rag.query.QueryAnalysisService;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.FactVerificationStatus;
import com.example.lms.transform.QueryTransformer;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.lang.reflect.Method;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Stream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Timeout;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

/**
 * Cross-lane API-first fallback matrix: every aux lane must make exactly one
 * bounded API attempt (LlmRouterAspect.apiAttempt + one chat), then the local
 * lane, then the existing heuristic/fail-soft stage. HTTP 401/403/429 and
 * timeout must degrade local with zero retries; a blank API answer degrades
 * per lane policy; no exception may reach the chat turn.
 */
class ApiLaneFallbackMatrixTest {

    private enum Lane {
        DISAMBIGUATION, CLAIM_VERIFY, FACT_VERIFY, FACT_STATUS,
        QUERY_ANALYSIS, QUERY_TRANSFORMER, KEYWORD_SELECTION, SELF_ASK
    }

    private enum Failure {
        HTTP_401(new dev.langchain4j.exception.HttpException(401, "synthetic_unauthorized")),
        HTTP_403(new dev.langchain4j.exception.HttpException(403, "synthetic_forbidden")),
        HTTP_429(new dev.langchain4j.exception.HttpException(429, "synthetic_rate_limited")),
        TIMEOUT(new dev.langchain4j.exception.TimeoutException("synthetic_timeout")),
        EMPTY(null);

        final RuntimeException error;
        Failure(RuntimeException error) { this.error = error; }
    }

    /** Lanes whose blank API answer degrades to the local lane (else the blank
        is terminal inside the lane and handled by the existing fail-soft path). */
    private static boolean emptyFallsToLocal(Lane lane) {
        return switch (lane) {
            case QUERY_ANALYSIS, QUERY_TRANSFORMER, KEYWORD_SELECTION, SELF_ASK -> true;
            case DISAMBIGUATION, CLAIM_VERIFY, FACT_VERIFY, FACT_STATUS -> false;
        };
    }

    private static final class ScriptedModel implements ChatModel {
        final Deque<String> script = new ArrayDeque<>();
        final AtomicInteger calls = new AtomicInteger();
        ScriptedModel(String... responses) { script.addAll(List.of(responses)); }
        @Override public ChatResponse chat(ChatMessage... messages) { return next(); }
        @Override public ChatResponse chat(List<ChatMessage> messages) { return next(); }
        private ChatResponse next() {
            calls.incrementAndGet();
            String text = script.isEmpty() ? "" : script.poll();
            return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
        }
    }

    private static final class FailingModel implements ChatModel {
        final RuntimeException failure;
        final AtomicInteger calls = new AtomicInteger();
        FailingModel(RuntimeException failure) { this.failure = failure; }
        @Override public ChatResponse chat(ChatMessage... messages) { return next(); }
        @Override public ChatResponse chat(List<ChatMessage> messages) { return next(); }
        private ChatResponse next() {
            calls.incrementAndGet();
            throw failure;
        }
    }

    private static ChatResponse resp(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }

    private static final class Probe {
        final LlmRouterAspect aspect = mock(LlmRouterAspect.class);
        final AtomicInteger attempts = new AtomicInteger();
        ChatModel apiModel;

        void arm(RuntimeException failure) {
            apiModel = failure == null
                    ? new ScriptedModel("")
                    : new FailingModel(failure);
            doAnswer(inv -> { attempts.incrementAndGet(); return apiModel; })
                    .when(aspect).apiAttempt(anyString(), anyInt(), anyInt());
        }

        int apiCalls() {
            if (apiModel instanceof ScriptedModel s) return s.calls.get();
            if (apiModel instanceof FailingModel f) return f.calls.get();
            return 0;
        }
    }

    private record Observed(int apiAttempts, int apiCalls, int localCalls, Object result) {}

    private interface LaneRun { Observed run(Probe probe, Failure failure) throws Exception; }

    static Stream<Arguments> matrix() {
        List<Arguments> out = new ArrayList<>();
        for (Lane lane : Lane.values()) {
            for (Failure f : Failure.values()) {
                out.add(Arguments.of(lane, f));
            }
        }
        return out.stream();
    }

    @AfterEach
    void clearTrace() {
        try { com.example.lms.search.TraceStore.clear(); } catch (RuntimeException ignored) {}
    }

    @ParameterizedTest(name = "{0} x {1}")
    @MethodSource("matrix")
    @Timeout(20)
    void laneFallsBackCleanly(Lane lane, Failure failure) throws Exception {
        Probe probe = new Probe();
        probe.arm(failure == Failure.EMPTY ? null : failure.error);
        Observed obs = assertDoesNotThrow(() -> driver(lane).run(probe, failure),
                lane + "/" + failure + " must not throw into the chat turn");

        int expectedCalls = lane == Lane.CLAIM_VERIFY && failure != Failure.EMPTY ? 2 : 1;
        assertEquals(expectedCalls, probe.attempts.get(),
                lane + "/" + failure + ": apiAttempt must run exactly once per aux call (no retry)");
        assertEquals(expectedCalls, obs.apiCalls(),
                lane + "/" + failure + ": api chat must run exactly once per aux call (no retry)");

        if (failure == Failure.EMPTY) {
            int expectedLocal = emptyFallsToLocal(lane)
                    ? (lane == Lane.CLAIM_VERIFY ? 2 : 1) : 0;
            assertEquals(expectedLocal, obs.localCalls(),
                    lane + "/EMPTY: local call count mismatch");
        } else {
            assertEquals(expectedCalls, obs.localCalls(),
                    lane + "/" + failure + ": local fallback must run exactly once per aux call");
        }
    }

    private LaneRun driver(Lane lane) {
        return switch (lane) {
            case DISAMBIGUATION -> this::runDisambig;
            case CLAIM_VERIFY -> this::runClaimVerify;
            case FACT_VERIFY -> this::runFactVerify;
            case FACT_STATUS -> this::runFactStatus;
            case QUERY_ANALYSIS -> this::runQueryAnalysis;
            case QUERY_TRANSFORMER -> this::runQueryTransformer;
            case KEYWORD_SELECTION -> this::runKeywordSelection;
            case SELF_ASK -> this::runSelfAsk;
        };
    }

    // ---- disambiguation 349293EA456B: blank API reply is terminal (existing blank path) ----
    private Observed runDisambig(Probe probe, Failure failure) throws Exception {
        LlmClient llmClient = mock(LlmClient.class);
        AtomicInteger localCalls = new AtomicInteger();
        doAnswer(inv -> { localCalls.incrementAndGet(); return "LOCAL"; })
                .when(llmClient).complete(anyString());
        QueryDisambiguationService service = new QueryDisambiguationService(
                llmClient, new ObjectMapper(), null, null, null);
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "disambigApiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "disambigApiRoute", "api3");
        ReflectionTestUtils.setField(service, "disambigApiTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "disambigApiMaxTokens", 256);
        Method m = QueryDisambiguationService.class.getDeclaredMethod(
                "callDisambiguationModel", String.class, NightmareBreaker.CallPermit.class, String.class);
        m.setAccessible(true);
        String out = (String) m.invoke(service, "rewrite prompt", null, "hash");
        if (failure != Failure.EMPTY) {
            assertEquals("LOCAL", out, "disambiguation must return the local answer after API failure");
        }
        return new Observed(probe.attempts.get(), probe.apiCalls(), localCalls.get(), out);
    }

    // ---- claim-verify 3F0657E50408: two bounded judge calls per verifyClaims ----
    private Observed runClaimVerify(Probe probe, Failure failure) {
        ScriptedModel judge = new ScriptedModel("[\"A factual claim.\"]", "[true]");
        ClaimVerifierService service = new ClaimVerifierService(judge, null, null, null);
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "claimVerifyApiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "claimVerifyApiRoute", "api3");
        ReflectionTestUtils.setField(service, "claimVerifyApiTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "claimVerifyApiMaxTokens", 512);
        ClaimVerifierService.VerificationResult result =
                service.verifyClaims("A factual claim.", "A factual claim.", "model");
        return new Observed(probe.attempts.get(), probe.apiCalls(), judge.calls.get(), result);
    }

    // ---- fact-verify AF501BDF9AEF (FactVerifierService.callChatModel) ----
    private Observed runFactVerify(Probe probe, Failure failure) {
        ScriptedModel local = new ScriptedModel("LOCAL_VERDICT");
        FactVerifierService service = new FactVerifierService(local,
                mock(FactStatusClassifier.class),
                mock(com.example.lms.service.verification.SourceAnalyzerService.class),
                mock(ClaimVerifierService.class),
                mock(com.example.lms.service.rag.guard.EvidenceGate.class),
                mock(com.example.lms.prompt.PromptBuilder.class));
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "factVerifyApiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "factVerifyApiRoute", "api3");
        ReflectionTestUtils.setField(service, "factVerifyApiTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "factVerifyApiMaxTokens", 512);
        String out = ReflectionTestUtils.invokeMethod(service, "callChatModel", "prompt");
        if (failure != Failure.EMPTY) {
            assertEquals("LOCAL_VERDICT", out, "fact-verify must return the local verdict after API failure");
        }
        return new Observed(probe.attempts.get(), probe.apiCalls(), local.calls.get(), out);
    }

    // ---- fact-verify AF501BDF9AEF (FactStatusClassifier.classify) ----
    @SuppressWarnings("unchecked")
    private Observed runFactStatus(Probe probe, Failure failure) {
        ScriptedModel judge = new ScriptedModel("CORRECTED");
        ObjectProvider<ChatModel> provider = mock(ObjectProvider.class);
        doAnswer(inv -> judge).when(provider).getIfAvailable();
        FactStatusClassifier service = new FactStatusClassifier(provider);
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "factStatusApiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "factStatusApiRoute", "api3");
        ReflectionTestUtils.setField(service, "factStatusApiTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "factStatusApiMaxTokens", 512);
        String context = "question text sample appears in this evidence line. "
                + "More supporting lines follow to exceed the eighty character minimum gate comfortably.";
        FactVerificationStatus status =
                service.classify("question text sample", context, "draft answer text", "model");
        if (failure != Failure.EMPTY) {
            assertEquals(FactVerificationStatus.CORRECTED, status,
                    "fact-status must classify via the local judge after API failure");
        }
        return new Observed(probe.attempts.get(), probe.apiCalls(), judge.calls.get(), status);
    }

    // ---- query-analysis AD91BA414203 ----
    private Observed runQueryAnalysis(Probe probe, Failure failure) {
        String localJson = "{\"intent\":\"INFO\",\"entities\":[\"galaxy\"],\"searchQueries\":[\"galaxy\"]}";
        ScriptedModel local = new ScriptedModel(localJson);
        QueryAnalysisService service = new QueryAnalysisService();
        ExecutorService executor = Executors.newSingleThreadExecutor();
        ReflectionTestUtils.setField(service, "chatModel", local);
        ReflectionTestUtils.setField(service, "llmFastExecutor", executor);
        ReflectionTestUtils.setField(service, "enabled", true);
        ReflectionTestUtils.setField(service, "timeoutMs", 2500L);
        ReflectionTestUtils.setField(service, "fallbackToExploration", true);
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(service, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "apiFirstMaxTokens", 512);
        QueryAnalysisResult out = service.analyze("galaxy s26 release date");
        assertEquals(QueryAnalysisResult.QueryIntent.INFO, out.intent(),
                "query-analysis must yield the local intent after API failure/blank");
        return new Observed(probe.attempts.get(), probe.apiCalls(), local.calls.get(), out);
    }

    // ---- query-transformer D6D4E019A409 (private runLLM) ----
    private Observed runQueryTransformer(Probe probe, Failure failure) throws Exception {
        ScriptedModel local = new ScriptedModel("local-rewrite");
        QueryTransformer transformer = new QueryTransformer(local, Map.of(), null);
        ReflectionTestUtils.setField(transformer, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(transformer, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(transformer, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(transformer, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(transformer, "apiFirstMaxTokens", 256);
        Method m = QueryTransformer.class.getDeclaredMethod("runLLM", String.class);
        m.setAccessible(true);
        String out = (String) m.invoke(transformer, "rewrite me please");
        assertEquals("local-rewrite", out,
                "query-transformer must return the local rewrite after API failure/blank");
        return new Observed(probe.attempts.get(), probe.apiCalls(), local.calls.get(), out);
    }

    // ---- keyword-selection 8A69B9AC464C (KeywordSelectionService.select) ----
    private Observed runKeywordSelection(Probe probe, Failure failure) {
        ScriptedModel local = new ScriptedModel("{\"must\":[\"local-kw\"]}");
        KeywordSelectionService service =
                new KeywordSelectionService(local, new QueryKeywordPromptBuilder());
        ReflectionTestUtils.setField(service, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(service, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(service, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(service, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(service, "apiFirstMaxTokens", 512);
        Optional<SelectedTerms> out = service.select("galaxy s26 release date", "general", 3);
        assertTrue(out.isPresent(), "keyword-selection must still answer after API failure/blank");
        assertTrue(out.get().getMust().contains("local-kw"),
                "keyword-selection must use the local terms after API failure/blank");
        return new Observed(probe.attempts.get(), probe.apiCalls(), local.calls.get(), out);
    }

    // ---- self-ask 8A69B9AC464C (SelfAskWebSearchRetriever.basicKeywords) ----
    private Observed runSelfAsk(Probe probe, Failure failure) {
        ScriptedModel local = new ScriptedModel("local-seed");
        SelfAskWebSearchRetriever retriever = new SelfAskWebSearchRetriever(null, local, null, null);
        ReflectionTestUtils.setField(retriever, "llmRouterAspect", probe.aspect);
        ReflectionTestUtils.setField(retriever, "apiFirstEnabled", true);
        ReflectionTestUtils.setField(retriever, "apiFirstRoute", "api3");
        ReflectionTestUtils.setField(retriever, "apiFirstTimeoutMs", 1200);
        ReflectionTestUtils.setField(retriever, "apiFirstMaxTokens", 256);
        ReflectionTestUtils.setField(retriever, "followupsPerLevel", 2);
        List<String> out = ReflectionTestUtils.invokeMethod(
                retriever, "basicKeywords", "galaxy s26 release date", true);
        assertEquals(List.of("local-seed"), out,
                "self-ask must return the local seed after API failure/blank");
        return new Observed(probe.attempts.get(), probe.apiCalls(), local.calls.get(), out);
    }
}
