package ai.abandonware.nova.orch.timebudget;

import ai.abandonware.nova.orch.zero100.Zero100BranchScheduler;
import ai.abandonware.nova.orch.zero100.Zero100SessionRegistry;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.entity.TranslationMemory;
import com.example.lms.llm.gateway.ChatFallbackPolicy;
import com.example.lms.llm.gateway.FallbackAwareChatModel;
import com.example.lms.llm.gateway.LlmFailureClass;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.search.probe.NeedleContribution;
import com.example.lms.search.probe.NeedleContributionEvaluator;
import com.example.lms.search.probe.NeedleOutcomeRewarder;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.SelfAskWebSearchRetriever;
import com.example.lms.service.reinforcement.RewardScoringEngine;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.exception.HttpException;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayList;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.when;

class TimeBudgetPivotAndGuardTest {

    @AfterEach
    void tearDown() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void separatesUnobservedZeroAndLowPositiveRemainingMsInTimeBudgetGuard() {
        var unobservedClean = TimeBudgetGuard.evaluate("BQ", 100L, 250L, 1000L, 1.00d,
                TimeBudgetGuard.Signals.builder().build());
        assertFalse(unobservedClean.forceFallback());
        assertEquals("time_budget_ok", unobservedClean.reason());
        assertEquals("NONE", unobservedClean.causeClass());

        var unobserved = TimeBudgetGuard.evaluate("BQ", 100L, 250L, 1000L, 0.90d,
                TimeBudgetGuard.Signals.builder().build());
        assertFalse(unobserved.forceFallback());
        assertEquals("time_budget_penalty", unobserved.reason());
        assertEquals("NONE", unobserved.causeClass());

        var exhausted = TimeBudgetGuard.evaluate("BQ", 100L, 250L, 1000L, 0.90d,
                TimeBudgetGuard.Signals.builder().remainingMs(0L).build());
        assertTrue(exhausted.forceFallback());
        assertEquals("parent_budget_exhausted", exhausted.reason());
        assertEquals("PARENT_BUDGET_EXHAUSTED", exhausted.causeClass());

        var lowPositive = TimeBudgetGuard.evaluate("BQ", 100L, 250L, 1000L, 0.90d,
                TimeBudgetGuard.Signals.builder().remainingMs(25L).build());
        assertTrue(lowPositive.forceFallback());
        assertEquals("REMAINING_BUDGET_LOW", lowPositive.causeClass());

        var rateLimited = TimeBudgetGuard.evaluate("ER", 120L, 250L, 1000L, 0.85d,
                TimeBudgetGuard.Signals.builder().remainingMs(800L).rateLimitCount(2).providerCoolingDown(true).build());
        assertEquals("PROVIDER_RATE_LIMIT_429", rateLimited.causeClass());
        assertNotEquals("PARENT_BUDGET_EXHAUSTED", rateLimited.causeClass());
    }

    @Test
    void adjustTimeboxesNeverExceedsObservedParentRemainingBudget() {
        Map<String, Long> base = Map.of("BQ", 400L, "ER", 300L, "RC", 250L);
        Map<String, Long> debits = Map.of("BQ", 350L);

        Map<String, Long> compat = TimeBudgetGuard.adjustTimeboxes(base, debits);
        assertEquals(100L, compat.get("BQ"));

        Map<String, Long> parentTight = TimeBudgetGuard.adjustTimeboxes(base, debits, 35L);
        assertEquals(35L, parentTight.get("BQ"));
        assertEquals(35L, parentTight.get("ER"));
        assertEquals(35L, parentTight.get("RC"));

        Map<String, Long> parentZero = TimeBudgetGuard.adjustTimeboxes(base, debits, 0L);
        assertEquals(0L, parentZero.get("BQ"));

        var slice = new Zero100SessionRegistry.Slice(
                "s1", 980L, 0L, 1005L, 250L, 3L, 0.1d,
                Zero100SessionRegistry.ClampMode.PRECISION_CLAMP, 2500L, 1000L, "q");
        var sched = Zero100BranchScheduler.schedule(slice, null);
        sched.laneTimeboxesMs().values().forEach(tb -> assertTrue(tb <= 25L, "lane timebox exceeded parent 25ms: " + tb));
    }

    @Test
    void parentTimeBudgetInheritancePropagatesCancellationAndReservesHeadroom() {
        TimeBudget parent = new TimeBudget(2_000L);
        TimeBudget child = parent.cappedTo(800L);
        assertFalse(child.expired());
        assertTrue(parent.usableRemainingMillis(500L) <= 1_500L);

        parent.cancel();
        assertTrue(parent.cancelled());
        assertTrue(child.cancelled());
        assertEquals(0L, child.remainingMillis());
        assertTrue(child.expired());
        assertTrue(TimeBudget.exhausted().expired());
    }

    @Test
    void coversMandatoryCounterexamplesAndPreservesRawRewards() {
        // 1) High expected reward, low success prob, no realized progress -> STOP without alternate, single PIVOT with alternate
        var trapNoAlt = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("rag_heavy")
                .alternateRoute(null)
                .elapsedMs(1200L)
                .budgetMs(5000L)
                .remainingMs(3800L)
                .expectedRawGain(0.90d)
                .successProbability(0.15d)
                .realizedVerifiedQuality(0.02d)
                .repeatedFailures(1)
                .sameFailureCause(true)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, trapNoAlt.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.DIMINISHING_MARGINAL_UTILITY, trapNoAlt.causeClass());

        var trapOnePivot = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("rag_heavy")
                .alternateRoute("vector_fast")
                .alternateExpectedGain(0.75d)
                .alternateSuccessProbability(0.85d)
                .elapsedMs(1200L)
                .budgetMs(5000L)
                .remainingMs(3800L)
                .expectedRawGain(0.90d)
                .successProbability(0.10d)
                .realizedVerifiedQuality(0.0d)
                .repeatedFailures(1)
                .sameFailureCause(true)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.PIVOT, trapOnePivot.action());
        assertEquals("vector_fast", trapOnePivot.selectedRoute());

        // Second evaluation cannot ping-pong back to visited rag_heavy
        var trapAfterPivot = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("vector_fast")
                .alternateRoute("rag_heavy")
                .visitedRoutes(Set.of("rag_heavy", "vector_fast"))
                .elapsedMs(1800L)
                .budgetMs(5000L)
                .remainingMs(3200L)
                .expectedRawGain(0.90d)
                .successProbability(0.10d)
                .realizedVerifiedQuality(0.0d)
                .repeatedFailures(2)
                .sameFailureCause(true)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, trapAfterPivot.action());

        // 2) Low initial score on complex prerequisite query with solid probability -> DEEPEN
        var deepen = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("graph_rag")
                .alternateRoute(null)
                .elapsedMs(400L)
                .budgetMs(6000L)
                .remainingMs(5600L)
                .estNextStepMs(500L)
                .realizedVerifiedQuality(0.10d)
                .expectedRawGain(0.65d)
                .successProbability(0.75d)
                .uncertainty(0.15d)
                .hasUnresolvedPrerequisite(true)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.DEEPEN, deepen.action());
        assertEquals(TimeBudgetPivotPolicy.UserNoticeCode.CHECKING_MORE_EVIDENCE, deepen.userNoticeCode());

        // 3) Search count/docs added > 0, zero used in top-N, qualityDelta <= 0 -> raw Needle reward preserved & policy stops expansion
        NeedleOutcomeRewarder rewarder = new NeedleOutcomeRewarder();
        NeedleContribution ineffective = NeedleContribution.of(5, 0, -0.02d);
        assertEquals(-0.2d, rewarder.computeReward(ineffective), 1e-6);

        var diminishing = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("self_ask")
                .alternateRoute(null)
                .elapsedMs(900L)
                .budgetMs(4000L)
                .remainingMs(3100L)
                .realizedVerifiedQuality(0.55d)
                .docsAdded(5)
                .docsUsedInTopN(0)
                .qualityDelta(-0.02d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.RETURN_PARTIAL, diminishing.action());
        assertEquals(TimeBudgetPivotPolicy.UserNoticeCode.LOW_MARGINAL_GAIN_ANSWER, diminishing.userNoticeCode());

        // 4) Short time sufficient verified gain -> early STOP (EVIDENCE_READY)
        var sufficient = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("direct")
                .elapsedMs(180L)
                .budgetMs(5000L)
                .remainingMs(4820L)
                .realizedVerifiedQuality(0.85d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, sufficient.action());
        assertEquals(TimeBudgetPivotPolicy.UserNoticeCode.EVIDENCE_READY, sufficient.userNoticeCode());

        // 5) Exhausted parent budget ALWAYS beats localWaitExpired and HTTP 429 (never HANDOFF or PIVOT)
        var exhaustedWithLocalWait = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("codex_web")
                .elapsedMs(5000L)
                .budgetMs(5000L)
                .remainingMs(0L)
                .localWaitExpired(true)
                .remoteTerminatedConfirmed(false)
                .realizedVerifiedQuality(0.0d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, exhaustedWithLocalWait.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.PARENT_BUDGET_EXHAUSTED, exhaustedWithLocalWait.causeClass());

        var elapsedExceedsBudgetWith429 = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("web_primary")
                .alternateRoute("vector_local")
                .elapsedMs(61_000L)
                .budgetMs(60_000L)
                .remainingMs(900_000L)
                .httpStatus(429)
                .realizedVerifiedQuality(0.0d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, elapsedExceedsBudgetWith429.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.PARENT_BUDGET_EXHAUSTED, elapsedExceedsBudgetWith429.causeClass());

        // 6) HTTP 429 with remaining parent budget -> PIVOT once, distinct from PARENT_BUDGET_EXHAUSTED
        var pivot429 = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("web_primary")
                .alternateRoute("vector_local")
                .elapsedMs(300L)
                .budgetMs(5000L)
                .remainingMs(4700L)
                .httpStatus(429)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.PIVOT, pivot429.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.PROVIDER_RATE_LIMIT_429, pivot429.causeClass());
        assertEquals("vector_local", pivot429.selectedRoute());

        TranslationMemory tm = new TranslationMemory("hash-raw-preserve");
        double rawMemScore = RewardScoringEngine.DEFAULT.score(tm, "query", 0.80d);
        assertTrue(rawMemScore > 0.25d && rawMemScore <= 1.0d);

        // 9 & 10) Local wait expired with budget left -> LOCAL_WAIT_EXPIRED; late arrival -> LATE_AFTER_DEADLINE STOP
        var localWait = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("codex_web")
                .elapsedMs(2000L)
                .budgetMs(6000L)
                .remainingMs(4000L)
                .localWaitExpired(true)
                .remoteTerminatedConfirmed(false)
                .realizedVerifiedQuality(0.40d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.LOCAL_WAIT_EXPIRED, localWait.causeClass());
        assertFalse(localWait.remoteTerminationConfirmed());

        var lateArrival = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("codex_web")
                .lateAfterDeadline(true)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, lateArrival.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.LATE_AFTER_DEADLINE, lateArrival.causeClass());
    }

    @Test
    void fallbackGatewayNeverSameRouteRetries429AndRefusesExhaustedParentBudget() {
        assertEquals(0, ChatFallbackPolicy.sameRouteRetries(LlmFailureClass.RATE_LIMIT_COOLDOWN));

        AtomicInteger primaryCalls = new AtomicInteger(0);
        AtomicInteger fallbackCalls = new AtomicInteger(0);
        ChatModel primary429 = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                primaryCalls.incrementAndGet();
                throw new HttpException(429, "rate limited");
            }
        };
        ChatModel fallbackOk = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                fallbackCalls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from("fallback-verified")).build();
            }
        };
        FallbackAwareChatModel gateway = new FallbackAwareChatModel(
                primary429, () -> fallbackOk, null, null, "openai:gpt-5", "gemini:flash");
        ChatRequest req = ChatRequest.builder().messages(List.of(UserMessage.from("hello"))).build();

        TimeBudgetContext.set(new TimeBudget(5_000L));
        try {
            assertThrows(HttpException.class, () -> gateway.chat(req));
            assertEquals(1, primaryCalls.get(), "429 must never sleep-and-retry the same primary route");
            assertEquals(0, fallbackCalls.get(), "429 is terminal zero-retry in gateway");
        } finally {
            TimeBudgetContext.clear();
        }

        // Definite pre-execution 404 (MODEL_MISSING) pivots once when parent budget is alive, but refuses when parent TimeBudget is exhausted
        AtomicInteger p404Calls = new AtomicInteger(0);
        ChatModel primary404 = new ChatModel() {
            @Override
            public ChatResponse doChat(ChatRequest chatRequest) {
                p404Calls.incrementAndGet();
                throw new HttpException(404, "model not found");
            }
        };
        FallbackAwareChatModel gateway404 = new FallbackAwareChatModel(
                primary404, () -> fallbackOk, null, null, "openai:gpt-5", "gemini:flash");
        fallbackCalls.set(0);
        TimeBudgetContext.set(new TimeBudget(5_000L));
        try {
            ChatResponse resp = gateway404.chat(req);
            assertEquals("fallback-verified", resp.aiMessage().text());
            assertEquals(1, p404Calls.get());
            assertEquals(1, fallbackCalls.get());
        } finally {
            TimeBudgetContext.clear();
        }

        // Counterexample 5: exhausted parent TimeBudget refuses execution before calling primary or fallback
        p404Calls.set(0);
        fallbackCalls.set(0);
        TimeBudgetContext.set(TimeBudget.exhausted());
        try {
            assertThrows(RuntimeException.class, () -> gateway404.chat(req));
            assertEquals(0, p404Calls.get());
            assertEquals(0, fallbackCalls.get());
        } finally {
            TimeBudgetContext.clear();
        }
    }

    @Test
    void selfAskRetrieverBlocksTavilyOnDiminishingUtilityAndDistinguishesStrikeFromSufficiency() {
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            AtomicInteger tavilyCalls = new AtomicInteger(0);
            WebSearchProvider provider = Mockito.mock(WebSearchProvider.class);
            when(provider.isEnabled()).thenReturn(true);
            when(provider.getName()).thenReturn("mockWeb");
            // Return identical snippet on initial search and follow-ups -> 0 new unique docs in BFS
            when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                    "Title: Official Spec\nURL: https://docs.example.org/spec\nSnippet: Alpha vs Beta architecture details"));

            ChatModel fastModel = Mockito.mock(ChatModel.class);
            SelfAskWebSearchRetriever retriever = new SelfAskWebSearchRetriever(provider, fastModel, null, null);
            ContentRetriever tavilySpy = q -> {
                tavilyCalls.incrementAndGet();
                return List.of(Content.from(TextSegment.from("tavily-extra")));
            };
            ReflectionTestUtils.setField(retriever, "selfAskEnabled", true);
            ReflectionTestUtils.setField(retriever, "maxDepth", 2);
            ReflectionTestUtils.setField(retriever, "webTopK", 2);
            ReflectionTestUtils.setField(retriever, "overallTopK", 6);
            ReflectionTestUtils.setField(retriever, "finalTopK", 6);
            ReflectionTestUtils.setField(retriever, "maxApiCallsPerQuery", 6);
            ReflectionTestUtils.setField(retriever, "followupsPerLevel", 2);
            ReflectionTestUtils.setField(retriever, "firstHitStopThreshold", 5);
            ReflectionTestUtils.setField(retriever, "selfAskTimeoutSec", 5);
            ReflectionTestUtils.setField(retriever, "perRequestTimeoutMs", 2000);
            ReflectionTestUtils.setField(retriever, "searchExecutor", pool);
            ReflectionTestUtils.setField(retriever, "tavily", tavilySpy);
            ReflectionTestUtils.setField(retriever, "needleContributionEvaluator", new NeedleContributionEvaluator());
            ReflectionTestUtils.setField(retriever, "needleOutcomeRewarder", new NeedleOutcomeRewarder());

            // Counterexample 3: BFS adds 0 unique docs -> stops on diminishing_marginal_utility and NEVER invokes Tavily
            TraceStore.clear();
            SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
            TimeBudgetContext.set(new TimeBudget(5_000L));
            try {
                List<Content> out = retriever.retrieve(QueryUtils.buildQuery("Alpha vs Beta 아키텍처 차이 비교 분석", Map.of()));
                assertFalse(out.isEmpty());
                assertEquals("diminishing_marginal_utility", TraceStore.get("selfask.pivotStop.reason"));
                assertEquals(0, tavilyCalls.get(), "Tavily supplemental search must be blocked after diminishing-utility stop");
            } finally {
                TimeBudgetContext.clear();
                TraceStore.clear();
            }

            // Counterexample 4: STRIKE skip with unverified single snippet must NOT falsely emit EVIDENCE_READY
            TraceStore.clear();
            SelfAskSearchBudget.beginRequest(ExecutionMode.STRIKE);
            TimeBudgetContext.set(new TimeBudget(5_000L));
            try {
                retriever.retrieve(QueryUtils.buildQuery("Alpha vs Beta 아키텍처 차이 비교 분석", Map.of()));
                assertNotEquals("EVIDENCE_READY", TraceStore.get("timeBudget.policy.userNoticeCode"));
            } finally {
                TimeBudgetContext.clear();
                TraceStore.clear();
            }
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void concurrentParallelThreadsShareSingleRequestLedgerAndSuppressDuplicateReward() throws Exception {
        TraceStore.clear();
        TraceStore.put("request.id", "req-concurrent-8");
        Map<String, Object> sharedContext = TraceStore.context();
        int threads = 8;
        CyclicBarrier barrier = new CyclicBarrier(threads);
        CountDownLatch done = new CountDownLatch(threads);
        List<TimeBudgetPivotPolicy.RequestLedger> seenLedgers = Collections.synchronizedList(new ArrayList<>());
        List<Double> awarded = Collections.synchronizedList(new ArrayList<>());
        AtomicReference<Throwable> failure = new AtomicReference<>();

        ExecutorService pool = Executors.newFixedThreadPool(threads);
        try {
            for (int i = 0; i < threads; i++) {
                pool.submit(() -> {
                    TraceStore.installContext(sharedContext);
                    try {
                        barrier.await(5, TimeUnit.SECONDS);
                        var ledger = TimeBudgetPivotPolicy.currentOrCreateLedger("direct");
                        seenLedgers.add(ledger);
                        ledger.addParallelWorkMs(50L);
                        double r = ledger.creditOnce("needle_cite", "https://example.org/doc1", 1.0d);
                        awarded.add(r);
                    } catch (Throwable t) {
                        failure.compareAndSet(null, t);
                    } finally {
                        TraceStore.clear();
                        done.countDown();
                    }
                });
            }
            assertTrue(done.await(10, TimeUnit.SECONDS));
            assertNull(failure.get());
            assertEquals(threads, seenLedgers.size());
            TimeBudgetPivotPolicy.RequestLedger first = seenLedgers.get(0);
            for (var l : seenLedgers) {
                assertSame(first, l, "All concurrent threads in the same request context must share one RequestLedger");
            }
            assertEquals(400L, first.cumulativeWorkMs());
            assertEquals(1.0d, awarded.stream().mapToDouble(Double::doubleValue).sum(), 1e-6);
            assertTrue(first.duplicateRewardSuppressed());
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void answerExecutionTracePreservesPolicyAndGraphRagFactsTogetherUnderByteBudgetAndRejectsForeignText() {
        String label = "observed_step_label_for_synthetic_receipt";
        var search = Map.<String, Object>ofEntries(
                Map.entry("engine", label), Map.entry("provider", label),
                Map.entry("stage", label), Map.entry("step", label), Map.entry("cause", label),
                Map.entry("outcome", label), Map.entry("failureReason", label),
                Map.entry("fallbackReason", label), Map.entry("delegationReason", label),
                Map.entry("queryHash", "123456789abc"), Map.entry("latencyMs", 1000L));

        var source = new LinkedHashMap<String, Object>();
        for (String key : new String[] {"web.codex.runs", "web.await.events", "web.brave.attempt.runs",
                "web.naver.filter.runs", "web.exa.runs"}) {
            source.put(key, Collections.nCopies(8, search));
        }
        // Existing GraphRAG & DynamicRoute facts (Counterexample 11)
        source.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        source.put("rag.dynamic.routeReason", "bounded_factual_lookup");
        source.put("rag.dynamic.kgActivated", true);
        source.put("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
        source.put("rag.attribution.contributingLanes", "CODEX_WEB");
        // All 11 timeBudget.policy.* facts
        source.put("timeBudget.policy.decision", "PIVOT");
        source.put("timeBudget.policy.causeClass", "DIMINISHING_MARGINAL_UTILITY");
        source.put("timeBudget.policy.pivotReason", "low_marginal_gain_pivot");
        source.put("timeBudget.policy.userNoticeCode", "PIVOTED_EFFICIENT_ROUTE");
        source.put("timeBudget.policy.elapsedMs", 820L);
        source.put("timeBudget.policy.budgetMs", 5000L);
        source.put("timeBudget.policy.remainingMs", 4180L);
        source.put("timeBudget.policy.reserveMs", 350L);
        source.put("timeBudget.policy.cumulativeWorkMs", 1640L);
        source.put("timeBudget.policy.routePath", "direct:self_ask");
        source.put("timeBudget.policy.duplicateRewardSuppressed", true);
        // Foreign context injection attempt (Counterexample 9)
        source.put("foreign.task.rawPrompt", "https://evil.example/leak?secret=123");

        var trace = AnswerExecutionTrace.capture(source, "chatgpt-oauth:gpt-6.2-sol", true, 820L);
        String encoded = trace.encode();
        assertNotNull(encoded);
        assertTrue(Base64.getUrlDecoder().decode(encoded).length <= 8_192);
        var decoded = AnswerExecutionTrace.decode(encoded);
        assertNotNull(decoded);

        assertEquals("HYBRID_AGENTIC_RAG", decoded.facts().get("rag.dynamic.route"));
        assertEquals(true, decoded.facts().get("rag.dynamic.kgActivated"));
        assertEquals("PARTIAL_WITH_RESIDUAL_FAILURE", decoded.facts().get("chat.subsystem.overallState"));
        assertEquals("CODEX_WEB", decoded.facts().get("rag.attribution.contributingLanes"));
        assertEquals("PIVOT", decoded.facts().get("timeBudget.policy.decision"));
        assertEquals("DIMINISHING_MARGINAL_UTILITY", decoded.facts().get("timeBudget.policy.causeClass"));
        assertEquals("PIVOTED_EFFICIENT_ROUTE", decoded.facts().get("timeBudget.policy.userNoticeCode"));
        assertEquals("direct:self_ask", decoded.facts().get("timeBudget.policy.routePath"));
        assertEquals(true, decoded.facts().get("timeBudget.policy.duplicateRewardSuppressed"));
        assertFalse(decoded.facts().containsKey("foreign.task.rawPrompt"));

        var rejected = AnswerExecutionTrace.capture(Map.of(
                "timeBudget.policy.decision", "INVENTED_STATE",
                "timeBudget.policy.userNoticeCode", "CLIENT_FABRICATED",
                "timeBudget.policy.routePath", "https://evil.example/leak"), null, false, 100L);
        assertFalse(rejected.facts().containsKey("timeBudget.policy.decision"));
        assertFalse(rejected.facts().containsKey("timeBudget.policy.userNoticeCode"));
        assertFalse(rejected.facts().containsKey("timeBudget.policy.routePath"));
    }

    @Test
    void executeWithSinglePivotInvokesAlternateExactlyOnceAndBlocksPingPong() {
        TraceStore.clear();
        AtomicInteger primaryCalls = new AtomicInteger(0);
        AtomicInteger altCalls = new AtomicInteger(0);

        var step1 = TimeBudgetPivotPolicy.executeWithSinglePivot(
                TimeBudgetPivotPolicy.Input.builder()
                        .currentRoute("rag_heavy")
                        .alternateRoute("vector_fast")
                        .alternateExpectedGain(0.75d)
                        .alternateSuccessProbability(0.85d)
                        .elapsedMs(1200L)
                        .budgetMs(5000L)
                        .remainingMs(3800L)
                        .expectedRawGain(0.90d)
                        .successProbability(0.10d)
                        .realizedVerifiedQuality(0.0d)
                        .repeatedFailures(1)
                        .sameFailureCause(true)
                        .build(),
                () -> {
                    primaryCalls.incrementAndGet();
                    return "primary";
                },
                route -> {
                    altCalls.incrementAndGet();
                    return "alt:" + route;
                });
        assertEquals(TimeBudgetPivotPolicy.Action.PIVOT, step1.evaluation().action());
        assertEquals(0, primaryCalls.get());
        assertEquals(1, altCalls.get());
        assertEquals("alt:vector_fast", step1.value());

        // Second step from vector_fast attempting to pivot back to visited rag_heavy MUST halt with 0 calls
        var ledger = TimeBudgetPivotPolicy.currentOrCreateLedger("rag_heavy");
        var step2 = TimeBudgetPivotPolicy.executeWithSinglePivot(
                TimeBudgetPivotPolicy.Input.builder()
                        .currentRoute("vector_fast")
                        .alternateRoute("rag_heavy")
                        .visitedRoutes(ledger.visitedRoutes())
                        .elapsedMs(1800L)
                        .budgetMs(5000L)
                        .remainingMs(3200L)
                        .expectedRawGain(0.90d)
                        .successProbability(0.10d)
                        .realizedVerifiedQuality(0.0d)
                        .repeatedFailures(2)
                        .sameFailureCause(true)
                        .build(),
                () -> {
                    primaryCalls.incrementAndGet();
                    return "primary";
                },
                route -> {
                    altCalls.incrementAndGet();
                    return "alt:" + route;
                });
        assertEquals(TimeBudgetPivotPolicy.Action.STOP, step2.evaluation().action());
        assertEquals(0, step2.primaryInvocations());
        assertEquals(0, step2.alternateInvocations());
        assertEquals(1, altCalls.get(), "Alternate must be invoked at most once across the request");
    }

    @Test
    void selfAskMidEvalStopsOnOffTopicNewDocAndDeepensOnRelevantMultiHopPrerequisite() {
        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            AtomicInteger tavilyCalls = new AtomicInteger(0);
            AtomicInteger searchCallIndex = new AtomicInteger(0);
            WebSearchProvider offTopicProvider = Mockito.mock(WebSearchProvider.class);
            when(offTopicProvider.isEnabled()).thenReturn(true);
            when(offTopicProvider.getName()).thenReturn("mockWeb");
            when(offTopicProvider.search(anyString(), anyInt())).thenAnswer(inv -> {
                int idx = searchCallIndex.getAndIncrement();
                if (idx == 0) {
                    return List.of("Title: Spec1\nURL: https://docs.example.org/spec1\nSnippet: Alpha architecture overview");
                }
                // Brand-new URL & snippet (levelUniqueAdded = 1 > 0), but zero query token relevance!
                return List.of("Title: Cooking\nURL: https://blog.example.com/pasta-" + idx + "\nSnippet: Tomato basil pasta boiling recipe");
            });

            ChatModel fastModel = Mockito.mock(ChatModel.class);
            SelfAskWebSearchRetriever retriever = new SelfAskWebSearchRetriever(offTopicProvider, fastModel, null, null);
            ContentRetriever tavilySpy = q -> {
                tavilyCalls.incrementAndGet();
                return List.of(Content.from(TextSegment.from("tavily-extra")));
            };
            ReflectionTestUtils.setField(retriever, "selfAskEnabled", true);
            ReflectionTestUtils.setField(retriever, "maxDepth", 2);
            ReflectionTestUtils.setField(retriever, "webTopK", 2);
            ReflectionTestUtils.setField(retriever, "overallTopK", 6);
            ReflectionTestUtils.setField(retriever, "finalTopK", 6);
            ReflectionTestUtils.setField(retriever, "maxApiCallsPerQuery", 6);
            ReflectionTestUtils.setField(retriever, "followupsPerLevel", 2);
            ReflectionTestUtils.setField(retriever, "firstHitStopThreshold", 5);
            ReflectionTestUtils.setField(retriever, "selfAskTimeoutSec", 5);
            ReflectionTestUtils.setField(retriever, "perRequestTimeoutMs", 2000);
            ReflectionTestUtils.setField(retriever, "searchExecutor", pool);
            ReflectionTestUtils.setField(retriever, "tavily", tavilySpy);

            // Counterexample 3 (new off-topic docs): levelUniqueAdded > 0 but relevantUsedInTopN == 0 -> stops & blocks Tavily!
            TraceStore.clear();
            SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
            TimeBudgetContext.set(new TimeBudget(5_000L));
            try {
                retriever.retrieve(QueryUtils.buildQuery("Alpha vs Beta 아키텍처 차이 비교", Map.of()));
                assertEquals("RETURN_PARTIAL", TraceStore.get("selfask.midEval.action"));
                assertEquals(0, tavilyCalls.get(), "Off-topic new docs with 0 relevant contribution must halt and block Tavily");
            } finally {
                TimeBudgetContext.clear();
                TraceStore.clear();
            }

            // Counterexample 2 (relevant multi-hop prerequisite): relevant new docs -> DEEPEN!
            AtomicInteger relIdx = new AtomicInteger(0);
            WebSearchProvider relevantProvider = Mockito.mock(WebSearchProvider.class);
            when(relevantProvider.isEnabled()).thenReturn(true);
            when(relevantProvider.getName()).thenReturn("mockWeb");
            when(relevantProvider.search(anyString(), anyInt())).thenAnswer(inv -> {
                int idx = relIdx.getAndIncrement();
                return List.of("Title: Official" + idx + "\nURL: https://docs.example.org/p" + idx
                        + "\nSnippet: Alpha Beta 아키텍처 protocol step " + idx);
            });
            SelfAskWebSearchRetriever deepRetriever = new SelfAskWebSearchRetriever(relevantProvider, fastModel, null, null);
            ReflectionTestUtils.setField(deepRetriever, "selfAskEnabled", true);
            ReflectionTestUtils.setField(deepRetriever, "maxDepth", 2);
            ReflectionTestUtils.setField(deepRetriever, "webTopK", 1);
            ReflectionTestUtils.setField(deepRetriever, "overallTopK", 8);
            ReflectionTestUtils.setField(deepRetriever, "finalTopK", 8);
            ReflectionTestUtils.setField(deepRetriever, "maxApiCallsPerQuery", 6);
            ReflectionTestUtils.setField(deepRetriever, "followupsPerLevel", 2);
            ReflectionTestUtils.setField(deepRetriever, "firstHitStopThreshold", 6);
            ReflectionTestUtils.setField(deepRetriever, "selfAskTimeoutSec", 5);
            ReflectionTestUtils.setField(deepRetriever, "perRequestTimeoutMs", 2000);
            ReflectionTestUtils.setField(deepRetriever, "searchExecutor", pool);

            TraceStore.clear();
            SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
            TimeBudgetContext.set(new TimeBudget(6_000L));
            try {
                List<Content> deepOut = deepRetriever.retrieve(QueryUtils.buildQuery("Alpha vs Beta 아키텍처 차이 비교", Map.of()));
                assertTrue(deepOut.size() >= 2);
                assertEquals("DEEPEN", TraceStore.get("selfask.midEval.action"));
            } finally {
                TimeBudgetContext.clear();
                TraceStore.clear();
            }
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void populateVerifiedFallbackFactsRequiresEvidenceAndCitationGatesBeforeSufficiency() {
        Map<String, Object> verified = Map.of("finalAnswer.releaseAllowed", true,
                "finalAnswer.releaseStatus", "APPROVE", "finalAnswer.verificationStatus", "pass");
        Map<String, Object> passedGate = new LinkedHashMap<>(verified);
        passedGate.put("rag.evidence.promotion.evidenceGatePassed", true);
        passedGate.put("rag.evidence.promotion.citationGateMinPassed", true);
        TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(passedGate, 2, true, 300L);
        assertEquals("sufficient_verified_evidence", passedGate.get("timeBudget.policy.pivotReason"));
        assertEquals("EVIDENCE_READY", passedGate.get("timeBudget.policy.userNoticeCode"));

        for (String gate : List.of("rag.evidence.promotion.evidenceGatePassed",
                "rag.evidence.promotion.citationGateMinPassed")) {
            Map<String, Object> failedGate = new LinkedHashMap<>(verified);
            failedGate.put("rag.evidence.promotion.evidenceGatePassed", true);
            failedGate.put("rag.evidence.promotion.citationGateMinPassed", true);
            failedGate.put(gate, false);
            TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(failedGate, 2, true, 300L);
            assertFalse(failedGate.containsKey("timeBudget.policy.pivotReason"), gate);
            assertFalse(failedGate.containsKey("timeBudget.policy.userNoticeCode"), gate);
        }

        Map<String, Object> direct = new LinkedHashMap<>(verified);
        TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(direct, 0, false, 300L);
        assertEquals("direct_verified_answer", direct.get("timeBudget.policy.pivotReason"));
    }

    @Test
    void fallbackPreservesObservedBudgetExhaustionWithoutInventingOtherMetrics() {
        TimeBudgetContext.set(TimeBudget.exhausted());
        try {
            Map<String, Object> facts = new LinkedHashMap<>(Map.of("finalAnswer.releaseAllowed", true));
            TimeBudgetPivotPolicy.populateVerifiedFallbackFacts(facts, 2, true, 63_301L);
            assertEquals("RETURN_PARTIAL", facts.get("timeBudget.policy.decision"));
            assertEquals("PARENT_BUDGET_EXHAUSTED", facts.get("timeBudget.policy.causeClass"));
            assertEquals(0L, facts.get("timeBudget.policy.remainingMs"));
            assertEquals(63_301L, facts.get("timeBudget.policy.elapsedMs"));
            for (String key : List.of("budgetMs", "reserveMs", "cumulativeWorkMs")) {
                assertFalse(facts.containsKey("timeBudget.policy." + key), key);
            }
        } finally {
            TimeBudgetContext.clear();
        }
    }
}
