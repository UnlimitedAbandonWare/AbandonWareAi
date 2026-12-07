package ai.abandonware.nova.orch.timebudget;

import ai.abandonware.nova.orch.zero100.Zero100BranchScheduler;
import ai.abandonware.nova.orch.zero100.Zero100SessionRegistry;
import com.abandonware.ai.addons.budget.TimeBudget;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.entity.TranslationMemory;
import com.example.lms.search.TraceStore;
import com.example.lms.search.probe.NeedleContribution;
import com.example.lms.search.probe.NeedleOutcomeRewarder;
import com.example.lms.service.reinforcement.RewardScoringEngine;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.Base64;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.*;

class TimeBudgetPivotAndGuardTest {

    @AfterEach
    void tearDown() {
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
        // 1) High expected reward, low success prob, no realized progress -> STOP or PIVOT (never blind CONTINUE)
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

        // 5 & 6) Parent budget exhausted vs HTTP 429 strictly separated; anti-ping-pong visitedRoutes
        var exhausted = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("self_ask")
                .elapsedMs(5000L)
                .budgetMs(5000L)
                .remainingMs(0L)
                .realizedVerifiedQuality(0.60d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.RETURN_PARTIAL, exhausted.action());
        assertEquals(TimeBudgetPivotPolicy.CauseClass.PARENT_BUDGET_EXHAUSTED, exhausted.causeClass());
        assertEquals(TimeBudgetPivotPolicy.UserNoticeCode.BUDGET_REACHED_PARTIAL, exhausted.userNoticeCode());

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

        // Visited route blocks ping-pong back to web_primary
        var blockedPingPong = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("vector_local")
                .alternateRoute("web_primary")
                .visitedRoutes(Set.of("web_primary", "vector_local"))
                .elapsedMs(600L)
                .budgetMs(5000L)
                .remainingMs(4400L)
                .httpStatus(429)
                .realizedVerifiedQuality(0.50d)
                .build());
        assertEquals(TimeBudgetPivotPolicy.Action.RETURN_PARTIAL, blockedPingPong.action());

        // 8) Duplicate reward suppression + parallel cumulative work accounting + raw RewardScoringEngine intact
        var ledger = new TimeBudgetPivotPolicy.RequestLedger("direct");
        ledger.addParallelWorkMs(400L);
        ledger.addParallelWorkMs(450L);
        assertEquals(850L, ledger.cumulativeWorkMs());
        assertEquals(0.75d, ledger.creditOnce("cite_check", "https://example.org/doc1", 0.75d), 1e-6);
        assertEquals(0.0d, ledger.creditOnce("cite_check", "https://example.org/doc1", 0.75d), 1e-6);
        assertTrue(ledger.duplicateRewardSuppressed());

        TranslationMemory tm = new TranslationMemory("hash-raw-preserve");
        double rawMemScore = RewardScoringEngine.DEFAULT.score(tm, "query", 0.80d);
        assertTrue(rawMemScore > 0.25d && rawMemScore <= 1.0d);

        // 9 & 10) Local wait expired without remote termination confirmation + late arrival quarantine
        var localWait = TimeBudgetPivotPolicy.evaluate(TimeBudgetPivotPolicy.Input.builder()
                .currentRoute("codex_web")
                .elapsedMs(3000L)
                .budgetMs(6000L)
                .remainingMs(3000L)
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
    void answerExecutionTraceRoundTripsAllElevenTimeBudgetPolicyFactsWithinByteBudget() {
        Map<String, Object> raw = Map.ofEntries(
                Map.entry("timeBudget.policy.decision", "PIVOT"),
                Map.entry("timeBudget.policy.causeClass", "DIMINISHING_MARGINAL_UTILITY"),
                Map.entry("timeBudget.policy.pivotReason", "low_marginal_gain_pivot"),
                Map.entry("timeBudget.policy.userNoticeCode", "PIVOTED_EFFICIENT_ROUTE"),
                Map.entry("timeBudget.policy.elapsedMs", 820L),
                Map.entry("timeBudget.policy.budgetMs", 5000L),
                Map.entry("timeBudget.policy.remainingMs", 4180L),
                Map.entry("timeBudget.policy.reserveMs", 350L),
                Map.entry("timeBudget.policy.cumulativeWorkMs", 1640L),
                Map.entry("timeBudget.policy.routePath", "direct:self_ask"),
                Map.entry("timeBudget.policy.duplicateRewardSuppressed", false));

        var trace = AnswerExecutionTrace.capture(raw, "chatgpt-oauth:gpt-6.2-sol", true, 820L);
        raw.forEach((k, v) -> assertEquals(v, trace.facts().get(k), k));
        String encoded = trace.encode();
        assertNotNull(encoded);
        assertTrue(Base64.getUrlDecoder().decode(encoded).length <= 8_192);
        var decoded = AnswerExecutionTrace.decode(encoded);
        assertNotNull(decoded);
        raw.forEach((k, v) -> assertEquals(v, decoded.facts().get(k), k));

        // Reject unallowlisted / private strings
        var rejected = AnswerExecutionTrace.capture(Map.of(
                "timeBudget.policy.decision", "INVENTED_STATE",
                "timeBudget.policy.userNoticeCode", "CLIENT_FABRICATED",
                "timeBudget.policy.routePath", "https://secret.example/path"), null, false, 10L);
        assertFalse(rejected.facts().containsKey("timeBudget.policy.decision"));
        assertFalse(rejected.facts().containsKey("timeBudget.policy.userNoticeCode"));
        assertFalse(rejected.facts().containsKey("timeBudget.policy.routePath"));
    }
}
