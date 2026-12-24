package ai.abandonware.nova.orch.timebudget;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;

import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Derived marginal-utility and time-budget pivot policy for live /chat requests (Work A).
 *
 * <p>Preserves raw reinforcement/router/needle reward signals untouched while governing
 * whether additional retrieval, reasoning, retry, or route switching has positive net value
 * within the authoritative parent {@link TimeBudget}. Runtime state is strictly request-scoped
 * and isolated from development-agent fleet budgets.
 */
public final class TimeBudgetPivotPolicy {

    public static final String LEDGER_TRACE_KEY = "timeBudget.policy.ledger.internal";
    public static final long DEFAULT_RESERVE_MS = 350L;
    public static final long DEFAULT_MIN_STEP_MS = 120L;
    public static final double DEFAULT_SUFFICIENCY_THRESHOLD = 0.78d;
    public static final double DEFAULT_PIVOT_HYSTERESIS = 0.06d;
    public static final double DEFAULT_MIN_NET_VALUE = 0.02d;

    private TimeBudgetPivotPolicy() {
    }

    public enum Action {
        CONTINUE,
        DEEPEN,
        REDUCE,
        PIVOT,
        COMPACT,
        HANDOFF,
        RETURN_PARTIAL,
        STOP
    }

    public enum CauseClass {
        NONE,
        PARENT_BUDGET_EXHAUSTED,
        STAGE_TIMEOUT,
        PROVIDER_RATE_LIMIT_429,
        AUTH_OR_FORBIDDEN,
        LOCAL_WAIT_EXPIRED,
        DIMINISHING_MARGINAL_UTILITY,
        CONTEXT_POLLUTION,
        USER_CANCELLED,
        LATE_AFTER_DEADLINE
    }

    public enum UserNoticeCode {
        NONE(null),
        EVIDENCE_READY("답변에 필요한 근거를 확보했습니다."),
        CHECKING_MORE_EVIDENCE("추가 근거를 확인하고 있습니다."),
        PIVOTED_EFFICIENT_ROUTE("더 효율적인 탐색 경로로 전환했습니다."),
        LOW_MARGINAL_GAIN_ANSWER("추가 검색의 효과가 낮아 확보한 근거로 답변합니다."),
        BUDGET_REACHED_PARTIAL("시간 예산에 도달하여 확인된 범위에서 답변합니다.");

        private final String koreanText;

        UserNoticeCode(String koreanText) {
            this.koreanText = koreanText;
        }

        public String koreanText() {
            return koreanText;
        }
    }

    public record Input(
            String currentRoute,
            String alternateRoute,
            long elapsedMs,
            long budgetMs,
            long remainingMs,
            long reserveMs,
            long estNextStepMs,
            long cumulativeWorkMs,
            double realizedVerifiedQuality,
            double expectedRawGain,
            double successProbability,
            double uncertainty,
            double alternateExpectedGain,
            double alternateSuccessProbability,
            double computeCostNorm,
            double opportunityCostNorm,
            double switchCostNorm,
            int docsAdded,
            int docsUsedInTopN,
            double qualityDelta,
            int repeatedFailures,
            boolean sameFailureCause,
            boolean hasUnresolvedPrerequisite,
            boolean hasSourceConflict,
            int httpStatus,
            boolean rateLimited,
            boolean stageTimedOut,
            boolean contextPolluted,
            boolean cancelled,
            boolean localWaitExpired,
            boolean remoteTerminatedConfirmed,
            boolean lateAfterDeadline,
            Set<String> visitedRoutes) {

        public static Builder builder() {
            return new Builder();
        }

        public static final class Builder {
            private String currentRoute = "direct";
            private String alternateRoute;
            private long elapsedMs;
            private long budgetMs = 5_000L;
            private long remainingMs = TimeBudgetGuard.UNOBSERVED_REMAINING_MS;
            private long reserveMs = DEFAULT_RESERVE_MS;
            private long estNextStepMs = 400L;
            private long cumulativeWorkMs;
            private double realizedVerifiedQuality;
            private double expectedRawGain = 0.35d;
            private double successProbability = 0.70d;
            private double uncertainty = 0.20d;
            private double alternateExpectedGain = 0.45d;
            private double alternateSuccessProbability = 0.75d;
            private double computeCostNorm = 0.05d;
            private double opportunityCostNorm = 0.02d;
            private double switchCostNorm = 0.06d;
            private int docsAdded;
            private int docsUsedInTopN = -1;
            private double qualityDelta;
            private int repeatedFailures;
            private boolean sameFailureCause;
            private boolean hasUnresolvedPrerequisite;
            private boolean hasSourceConflict;
            private int httpStatus;
            private boolean rateLimited;
            private boolean stageTimedOut;
            private boolean contextPolluted;
            private boolean cancelled;
            private boolean localWaitExpired;
            private boolean remoteTerminatedConfirmed;
            private boolean lateAfterDeadline;
            private Set<String> visitedRoutes = Set.of();

            public Builder currentRoute(String v) { this.currentRoute = sanitizeRouteToken(v, "direct"); return this; }
            public Builder alternateRoute(String v) { this.alternateRoute = v == null || v.isBlank() ? null : sanitizeRouteToken(v, null); return this; }
            public Builder elapsedMs(long v) { this.elapsedMs = Math.max(0L, v); return this; }
            public Builder budgetMs(long v) { this.budgetMs = Math.max(1L, v); return this; }
            public Builder remainingMs(long v) { this.remainingMs = Math.max(TimeBudgetGuard.UNOBSERVED_REMAINING_MS, v); return this; }
            public Builder reserveMs(long v) { this.reserveMs = Math.max(0L, v); return this; }
            public Builder estNextStepMs(long v) { this.estNextStepMs = Math.max(1L, v); return this; }
            public Builder cumulativeWorkMs(long v) { this.cumulativeWorkMs = Math.max(0L, v); return this; }
            public Builder realizedVerifiedQuality(double v) { this.realizedVerifiedQuality = clamp01(v); return this; }
            public Builder expectedRawGain(double v) { this.expectedRawGain = clamp01(v); return this; }
            public Builder successProbability(double v) { this.successProbability = clamp01(v); return this; }
            public Builder uncertainty(double v) { this.uncertainty = clamp01(v); return this; }
            public Builder alternateExpectedGain(double v) { this.alternateExpectedGain = clamp01(v); return this; }
            public Builder alternateSuccessProbability(double v) { this.alternateSuccessProbability = clamp01(v); return this; }
            public Builder computeCostNorm(double v) { this.computeCostNorm = clamp01(v); return this; }
            public Builder opportunityCostNorm(double v) { this.opportunityCostNorm = clamp01(v); return this; }
            public Builder switchCostNorm(double v) { this.switchCostNorm = clamp01(v); return this; }
            public Builder docsAdded(int v) { this.docsAdded = Math.max(0, v); return this; }
            public Builder docsUsedInTopN(int v) { this.docsUsedInTopN = v; return this; }
            public Builder qualityDelta(double v) { this.qualityDelta = Double.isFinite(v) ? Math.max(-1.0d, Math.min(1.0d, v)) : 0.0d; return this; }
            public Builder repeatedFailures(int v) { this.repeatedFailures = Math.max(0, v); return this; }
            public Builder sameFailureCause(boolean v) { this.sameFailureCause = v; return this; }
            public Builder hasUnresolvedPrerequisite(boolean v) { this.hasUnresolvedPrerequisite = v; return this; }
            public Builder hasSourceConflict(boolean v) { this.hasSourceConflict = v; return this; }
            public Builder httpStatus(int v) { this.httpStatus = v; return this; }
            public Builder rateLimited(boolean v) { this.rateLimited = v; return this; }
            public Builder stageTimedOut(boolean v) { this.stageTimedOut = v; return this; }
            public Builder contextPolluted(boolean v) { this.contextPolluted = v; return this; }
            public Builder cancelled(boolean v) { this.cancelled = v; return this; }
            public Builder localWaitExpired(boolean v) { this.localWaitExpired = v; return this; }
            public Builder remoteTerminatedConfirmed(boolean v) { this.remoteTerminatedConfirmed = v; return this; }
            public Builder lateAfterDeadline(boolean v) { this.lateAfterDeadline = v; return this; }
            public Builder visitedRoutes(Set<String> v) {
                if (v == null || v.isEmpty()) {
                    this.visitedRoutes = Set.of();
                } else {
                    LinkedHashSet<String> clean = new LinkedHashSet<>();
                    for (String item : v) {
                        String tok = sanitizeRouteToken(item, null);
                        if (tok != null) clean.add(tok);
                    }
                    this.visitedRoutes = Collections.unmodifiableSet(clean);
                }
                return this;
            }

            public Input build() {
                long effCumulative = Math.max(elapsedMs, cumulativeWorkMs);
                return new Input(currentRoute, alternateRoute, elapsedMs, budgetMs, remainingMs, reserveMs,
                        estNextStepMs, effCumulative, realizedVerifiedQuality, expectedRawGain,
                        successProbability, uncertainty, alternateExpectedGain, alternateSuccessProbability,
                        computeCostNorm, opportunityCostNorm, switchCostNorm, docsAdded, docsUsedInTopN,
                        qualityDelta, repeatedFailures, sameFailureCause, hasUnresolvedPrerequisite,
                        hasSourceConflict, httpStatus, rateLimited, stageTimedOut, contextPolluted,
                        cancelled, localWaitExpired, remoteTerminatedConfirmed, lateAfterDeadline, visitedRoutes);
            }
        }
    }

    public record Evaluation(
            Action action,
            CauseClass causeClass,
            String pivotReason,
            UserNoticeCode userNoticeCode,
            String selectedRoute,
            String routePath,
            long elapsedMs,
            long budgetMs,
            long remainingMs,
            long reserveMs,
            long usableRemainingMs,
            long cumulativeWorkMs,
            double marginalNetValue,
            double realizedVerifiedQuality,
            boolean remoteTerminationConfirmed,
            boolean duplicateRewardSuppressed) {
    }

    /** Request-scoped ledger tracking cumulative parallel work, route transitions, and reward deduplication. */
    public static final class RequestLedger {
        private final AtomicLong cumulativeWorkMs = new AtomicLong(0L);
        private final Set<String> seenRewardKeys = ConcurrentHashMap.newKeySet();
        private final AtomicBoolean duplicateRewardSuppressed = new AtomicBoolean(false);
        private final LinkedHashSet<String> routeHistory = new LinkedHashSet<>();

        public RequestLedger(String initialRoute) {
            String first = sanitizeRouteToken(initialRoute, "direct");
            routeHistory.add(first);
        }

        public long addParallelWorkMs(long workMs) {
            return cumulativeWorkMs.addAndGet(Math.max(0L, workMs));
        }

        public long cumulativeWorkMs() {
            return cumulativeWorkMs.get();
        }

        /**
         * Credits a logical reward key at most once per request regardless of how many parallel
         * lanes or retries report the same criterion + canonical evidence locator.
         */
        public double creditOnce(String criterionId, String canonicalEvidenceId, double rawReward) {
            String safeCrit = sanitizeRouteToken(criterionId, "default");
            String safeEv = canonicalEvidenceId == null ? "none" : canonicalEvidenceId.trim().toLowerCase(Locale.ROOT);
            String key = safeCrit + "|" + safeEv;
            if (!seenRewardKeys.add(key)) {
                duplicateRewardSuppressed.set(true);
                return 0.0d;
            }
            return Double.isFinite(rawReward) ? rawReward : 0.0d;
        }

        public boolean duplicateRewardSuppressed() {
            return duplicateRewardSuppressed.get();
        }

        public synchronized void recordRoute(String route) {
            String clean = sanitizeRouteToken(route, null);
            if (clean != null && routeHistory.size() < 6) {
                routeHistory.add(clean);
            }
        }

        public synchronized Set<String> visitedRoutes() {
            return Set.copyOf(routeHistory);
        }

        public synchronized String routePath() {
            return routeHistory.isEmpty() ? "direct" : String.join(":", routeHistory);
        }
    }

    private static final Object LEDGER_INIT_LOCK = new Object();

    public static RequestLedger currentOrCreateLedger(String initialRoute) {
        Map<String, Object> ctx = TraceStore.context();
        if (ctx == null) {
            return new RequestLedger(initialRoute);
        }
        Object existing = ctx.get(LEDGER_TRACE_KEY);
        if (existing instanceof RequestLedger ledger) {
            return ledger;
        }
        synchronized (LEDGER_INIT_LOCK) {
            Object recheck = ctx.get(LEDGER_TRACE_KEY);
            if (recheck instanceof RequestLedger ledger) {
                return ledger;
            }
            RequestLedger created = new RequestLedger(initialRoute);
            TraceStore.putInternal(LEDGER_TRACE_KEY, created);
            return created;
        }
    }

    /**
     * 3-regime scaling curve F(x, g):
     * 1) fast initial gain, 2) prerequisite-unlocked steep gain, 3) diminishing returns plateau.
     */
    public static double threeRegimeCurveGain(
            double normalizedSpend,
            double deltaSpend,
            boolean prerequisiteSatisfied,
            boolean prerequisiteResolvableInStep) {
        double x0 = Math.max(0.0d, normalizedSpend);
        double x1 = Math.max(x0, x0 + Math.max(0.0d, deltaSpend));
        double before = curveValue(x0, prerequisiteSatisfied);
        double after = curveValue(x1, prerequisiteSatisfied || prerequisiteResolvableInStep);
        return round4(Math.max(0.0d, after - before));
    }

    private static double curveValue(double x, boolean g) {
        double b1 = 0.25d;
        double b2 = 0.65d;
        double a1 = 0.45d;
        double a2 = 0.40d;
        double a3 = 0.15d;
        double alpha = 6.0d;
        double beta = 3.0d;
        double fast = a1 * ((1.0d - Math.exp(-alpha * Math.min(x, b1))) / (1.0d - Math.exp(-alpha * b1)));
        double steep = g ? a2 * clamp01((x - b1) / (b2 - b1)) : 0.0d;
        double tail = g && x > b2 ? a3 * (1.0d - Math.exp(-beta * (x - b2))) : 0.0d;
        return clamp01(fast + steep + tail);
    }

    public static Evaluation evaluate(Input in) {
        return evaluate(in, false);
    }

    public static Evaluation evaluate(Input in, boolean duplicateSuppressed) {
        Objects.requireNonNull(in, "input");
        String curRoute = sanitizeRouteToken(in.currentRoute(), "direct");
        LinkedHashSet<String> visited = new LinkedHashSet<>(in.visitedRoutes());
        visited.add(curRoute);
        boolean remainingObserved = in.remainingMs() >= 0L;
        long budgetRemaining = Math.max(0L, in.budgetMs() - in.elapsedMs());
        long effectiveRemaining = remainingObserved ? Math.min(in.remainingMs(), budgetRemaining) : budgetRemaining;
        long usableRemaining = Math.max(0L, effectiveRemaining - in.reserveMs());

        // 1. User cancellation
        if (in.cancelled()) {
            return buildEval(Action.STOP, CauseClass.USER_CANCELLED, "user_cancelled",
                    UserNoticeCode.NONE, curRoute, visited, in, effectiveRemaining, usableRemaining, -1.0d, false, duplicateSuppressed);
        }

        // 2. Late response arriving after fallback/deadline — quarantine, never trigger new execution
        if (in.lateAfterDeadline()) {
            return buildEval(Action.STOP, CauseClass.LATE_AFTER_DEADLINE, "late_response_quarantined",
                    UserNoticeCode.NONE, curRoute, visited, in, effectiveRemaining, usableRemaining, -1.0d, false, duplicateSuppressed);
        }

        // 3. Non-retryable 401/403 auth or entitlement failure
        if (in.httpStatus() == 401 || in.httpStatus() == 403) {
            return buildEval(Action.STOP, CauseClass.AUTH_OR_FORBIDDEN, "auth_or_forbidden_stop",
                    UserNoticeCode.NONE, curRoute, visited, in, effectiveRemaining, usableRemaining, -1.0d, true, duplicateSuppressed);
        }

        // 4. Authoritative parent budget exhausted (or inside mandatory verification/response reserve)
        // Checked BEFORE localWaitExpired so exhausted parent budget never emits HANDOFF or new investment.
        if ((remainingObserved && in.remainingMs() == 0L) || effectiveRemaining == 0L || usableRemaining < DEFAULT_MIN_STEP_MS) {
            Action act = in.realizedVerifiedQuality() >= 0.15d ? Action.RETURN_PARTIAL : Action.STOP;
            return buildEval(act, CauseClass.PARENT_BUDGET_EXHAUSTED, "parent_budget_exhausted",
                    UserNoticeCode.BUDGET_REACHED_PARTIAL, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, -0.50d,
                    in.remoteTerminatedConfirmed(), duplicateSuppressed);
        }

        // 5. Local wait expiry without confirmed remote termination — never claim remote terminated
        if (in.localWaitExpired() && !in.remoteTerminatedConfirmed()) {
            Action act = in.realizedVerifiedQuality() >= 0.15d ? Action.RETURN_PARTIAL : Action.HANDOFF;
            return buildEval(act, CauseClass.LOCAL_WAIT_EXPIRED, "local_wait_expired_remote_unconfirmed",
                    in.realizedVerifiedQuality() >= 0.15d ? UserNoticeCode.BUDGET_REACHED_PARTIAL : UserNoticeCode.NONE,
                    curRoute, visited, in, effectiveRemaining, usableRemaining, -0.25d, false, duplicateSuppressed);
        }

        // 6. Provider HTTP 429 / cooldown — distinct from parent time-budget exhaustion!
        if (in.httpStatus() == 429 || in.rateLimited()) {
            boolean canPivot = in.alternateRoute() != null
                    && !visited.contains(in.alternateRoute())
                    && usableRemaining >= in.estNextStepMs();
            if (canPivot) {
                visited.add(in.alternateRoute());
                return buildEval(Action.PIVOT, CauseClass.PROVIDER_RATE_LIMIT_429, "provider_429_pivot_alternate",
                        UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, in.alternateRoute(), visited, in,
                        effectiveRemaining, usableRemaining, 0.20d, false, duplicateSuppressed);
            }
            Action act = in.realizedVerifiedQuality() >= 0.15d ? Action.RETURN_PARTIAL : Action.STOP;
            return buildEval(act, CauseClass.PROVIDER_RATE_LIMIT_429, "provider_429_no_replay",
                    UserNoticeCode.NONE, curRoute, visited, in, effectiveRemaining, usableRemaining, -0.40d, false, duplicateSuppressed);
        }

        // 7. Context pollution — compact before continuing if verified progress exists
        if (in.contextPolluted()) {
            Action act = usableRemaining >= in.estNextStepMs() ? Action.COMPACT : Action.RETURN_PARTIAL;
            return buildEval(act, CauseClass.CONTEXT_POLLUTION, "context_pollution_compact",
                    UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, 0.05d, false, duplicateSuppressed);
        }

        // 8. Early sufficiency — prevent chasing higher reward when verified evidence already suffices
        if (in.realizedVerifiedQuality() >= DEFAULT_SUFFICIENCY_THRESHOLD
                && !in.hasUnresolvedPrerequisite()
                && !in.hasSourceConflict()) {
            return buildEval(Action.STOP, CauseClass.NONE, "sufficient_verified_evidence",
                    UserNoticeCode.EVIDENCE_READY, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, 0.0d, true, duplicateSuppressed);
        }

        // 9. Marginal net investment value (forward-looking only; sunk elapsedMs never biases staying)
        double normSpend = clamp01(in.elapsedMs() / (double) Math.max(1L, in.budgetMs()));
        double deltaSpend = clamp01(in.estNextStepMs() / (double) Math.max(1L, in.budgetMs()));
        double curveGain = threeRegimeCurveGain(
                normSpend,
                deltaSpend,
                !in.hasUnresolvedPrerequisite(),
                in.hasUnresolvedPrerequisite() && in.successProbability() >= 0.40d);
        double headRoomQuality = Math.max(0.0d, 1.0d - in.realizedVerifiedQuality());
        double effectiveGain = Math.min(headRoomQuality, 0.55d * in.expectedRawGain() + 0.45d * curveGain);
        double timeCost = 0.35d * clamp01(in.estNextStepMs() / (double) Math.max(1L, usableRemaining));
        double currentNet = round4(
                (in.successProbability() * (1.0d - in.uncertainty()) * effectiveGain)
                        - timeCost
                        - (0.25d * in.computeCostNorm())
                        - (0.20d * in.opportunityCostNorm()));

        boolean altAvailable = in.alternateRoute() != null
                && !visited.contains(in.alternateRoute())
                && usableRemaining >= in.estNextStepMs();
        double altNet = Double.NEGATIVE_INFINITY;
        if (altAvailable) {
            double altGain = Math.min(headRoomQuality, in.alternateExpectedGain());
            altNet = round4(
                    (in.alternateSuccessProbability() * (1.0d - 0.5d * in.uncertainty()) * altGain)
                            - timeCost
                            - (0.20d * in.computeCostNorm())
                            - (0.20d * in.opportunityCostNorm())
                            - in.switchCostNorm());
        }

        boolean zeroContributionSearch = in.docsAdded() > 0
                && in.docsUsedInTopN() == 0
                && in.qualityDelta() <= 0.01d;
        boolean repeatedStall = in.repeatedFailures() >= 1 && in.sameFailureCause();
        boolean unverifiedHighRewardTrap = in.expectedRawGain() >= 0.70d
                && in.successProbability() < 0.25d
                && in.realizedVerifiedQuality() <= 0.05d;

        if (in.stageTimedOut()) {
            if (altAvailable && altNet > DEFAULT_MIN_NET_VALUE) {
                visited.add(in.alternateRoute());
                return buildEval(Action.PIVOT, CauseClass.STAGE_TIMEOUT, "stage_timeout_pivot_alternate",
                        UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, in.alternateRoute(), visited, in,
                        effectiveRemaining, usableRemaining, altNet, false, duplicateSuppressed);
            }
            Action act = in.realizedVerifiedQuality() > 0.0d ? Action.RETURN_PARTIAL : Action.REDUCE;
            return buildEval(act, CauseClass.STAGE_TIMEOUT, "stage_timeout_bounded_reduce",
                    in.realizedVerifiedQuality() > 0.0d ? UserNoticeCode.BUDGET_REACHED_PARTIAL : UserNoticeCode.NONE,
                    curRoute, visited, in, effectiveRemaining, usableRemaining, currentNet, false, duplicateSuppressed);
        }

        if (zeroContributionSearch || repeatedStall || unverifiedHighRewardTrap) {
            if (altAvailable && altNet > Math.max(DEFAULT_MIN_NET_VALUE, currentNet + DEFAULT_PIVOT_HYSTERESIS)) {
                visited.add(in.alternateRoute());
                return buildEval(Action.PIVOT, CauseClass.DIMINISHING_MARGINAL_UTILITY, "low_marginal_gain_pivot",
                        UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, in.alternateRoute(), visited, in,
                        effectiveRemaining, usableRemaining, altNet, false, duplicateSuppressed);
            }
            if (in.realizedVerifiedQuality() >= 0.15d && !unverifiedHighRewardTrap) {
                return buildEval(Action.RETURN_PARTIAL, CauseClass.DIMINISHING_MARGINAL_UTILITY, "low_marginal_gain_return_partial",
                        UserNoticeCode.LOW_MARGINAL_GAIN_ANSWER, curRoute, visited, in,
                        effectiveRemaining, usableRemaining, currentNet, true, duplicateSuppressed);
            }
            Action stopOrReduce = unverifiedHighRewardTrap || in.repeatedFailures() >= 2 ? Action.STOP : Action.REDUCE;
            return buildEval(stopOrReduce, CauseClass.DIMINISHING_MARGINAL_UTILITY,
                    stopOrReduce == Action.STOP ? "unverified_reward_trap_stop" : "low_marginal_gain_reduce",
                    UserNoticeCode.LOW_MARGINAL_GAIN_ANSWER, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, currentNet, false, duplicateSuppressed);
        }

        // Sunk-cost-free pivot when an unvisited alternative beats current route by hysteresis
        if (altAvailable && altNet > currentNet + DEFAULT_PIVOT_HYSTERESIS && altNet > DEFAULT_MIN_NET_VALUE) {
            visited.add(in.alternateRoute());
            return buildEval(Action.PIVOT, CauseClass.NONE, "superior_marginal_alternative",
                    UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, in.alternateRoute(), visited, in,
                    effectiveRemaining, usableRemaining, altNet, false, duplicateSuppressed);
        }

        // Prerequisite steep-gain regime: low initial score on a hard multi-hop query should DEEPEN, not quit early
        if ((in.hasUnresolvedPrerequisite() || in.hasSourceConflict())
                && in.successProbability() >= 0.40d
                && usableRemaining >= in.estNextStepMs() * 2L
                && currentNet >= DEFAULT_MIN_NET_VALUE) {
            return buildEval(Action.DEEPEN, CauseClass.NONE, "prerequisite_or_conflict_deepen",
                    UserNoticeCode.CHECKING_MORE_EVIDENCE, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, currentNet, false, duplicateSuppressed);
        }

        if (usableRemaining < in.estNextStepMs() * 2L || currentNet < DEFAULT_MIN_NET_VALUE) {
            if (in.realizedVerifiedQuality() >= 0.45d && currentNet < DEFAULT_MIN_NET_VALUE) {
                return buildEval(Action.RETURN_PARTIAL, CauseClass.DIMINISHING_MARGINAL_UTILITY, "marginal_plateau_answer_now",
                        UserNoticeCode.LOW_MARGINAL_GAIN_ANSWER, curRoute, visited, in,
                        effectiveRemaining, usableRemaining, currentNet, true, duplicateSuppressed);
            }
            return buildEval(Action.REDUCE, CauseClass.NONE, "tight_remaining_budget_reduce",
                    UserNoticeCode.CHECKING_MORE_EVIDENCE, curRoute, visited, in,
                    effectiveRemaining, usableRemaining, currentNet, false, duplicateSuppressed);
        }

        return buildEval(Action.CONTINUE, CauseClass.NONE, "positive_marginal_progress",
                UserNoticeCode.NONE, curRoute, visited, in, effectiveRemaining, usableRemaining, currentNet, false, duplicateSuppressed);
    }

    public static void publishToTrace(Evaluation eval, boolean emitLiveEvent) {
        if (eval == null) {
            return;
        }
        TraceStore.put("timeBudget.policy.decision", eval.action().name());
        TraceStore.put("timeBudget.policy.causeClass", eval.causeClass().name());
        TraceStore.put("timeBudget.policy.pivotReason", eval.pivotReason());
        if (eval.userNoticeCode() != null && eval.userNoticeCode() != UserNoticeCode.NONE) {
            TraceStore.put("timeBudget.policy.userNoticeCode", eval.userNoticeCode().name());
        }
        TraceStore.put("timeBudget.policy.elapsedMs", Math.max(0L, eval.elapsedMs()));
        TraceStore.put("timeBudget.policy.budgetMs", Math.max(0L, eval.budgetMs()));
        TraceStore.put("timeBudget.policy.remainingMs", Math.max(0L, eval.remainingMs()));
        TraceStore.put("timeBudget.policy.reserveMs", Math.max(0L, eval.reserveMs()));
        TraceStore.put("timeBudget.policy.cumulativeWorkMs", Math.max(0L, eval.cumulativeWorkMs()));
        TraceStore.put("timeBudget.policy.routePath", eval.routePath());
        TraceStore.put("timeBudget.policy.duplicateRewardSuppressed", eval.duplicateRewardSuppressed());

        if (emitLiveEvent && eval.userNoticeCode() != null && eval.userNoticeCode().koreanText() != null) {
            try {
                ChatRunExecutionContext.reportExecutionEvent(new ChatStreamEvent.ExecutionEventSignal(
                        "PLAN_UPDATED",
                        "COMPLETED",
                        "budget:policy",
                        null,
                        null,
                        null,
                        System.currentTimeMillis(),
                        (int) Math.min((long) Integer.MAX_VALUE, Math.max(0L, eval.elapsedMs())),
                        null,
                        eval.userNoticeCode().name(),
                        null,
                        eval.action().name(),
                        eval.userNoticeCode().koreanText()));
            } catch (Throwable ignored) {
                // Non-fatal in unit/offline contexts without live stream sink.
            }
        }
    }

    public static long observedParentRemainingMs() {
        TimeBudget tb = TimeBudgetContext.get();
        return tb == null ? TimeBudgetGuard.UNOBSERVED_REMAINING_MS : Math.max(0L, tb.remainingMillis());
    }

    public record PivotExecutionResult<T>(
            Evaluation evaluation,
            T value,
            int primaryInvocations,
            int alternateInvocations) {
    }

    /**
     * Executes a step under marginal-utility policy:
     * - STOP / RETURN_PARTIAL / HANDOFF: 0 primary calls, 0 alternate calls.
     * - PIVOT: 0 further primary calls, exactly 1 alternate call on the unvisited selectedRoute.
     * - CONTINUE / DEEPEN / REDUCE / COMPACT: 1 primary call, 0 alternate calls.
     */
    public static <T> PivotExecutionResult<T> executeWithSinglePivot(
            Input input,
            java.util.function.Supplier<T> primaryStep,
            java.util.function.Function<String, T> alternateStep) {
        Objects.requireNonNull(input, "input");
        RequestLedger ledger = currentOrCreateLedger(input.currentRoute());
        Evaluation eval = evaluate(input, ledger.duplicateRewardSuppressed());
        publishToTrace(eval, false);
        if (eval.action() == Action.STOP
                || eval.action() == Action.RETURN_PARTIAL
                || eval.action() == Action.HANDOFF) {
            return new PivotExecutionResult<>(eval, null, 0, 0);
        }
        if (eval.action() == Action.PIVOT) {
            ledger.recordRoute(eval.selectedRoute());
            if (alternateStep == null) {
                return new PivotExecutionResult<>(eval, null, 0, 0);
            }
            T altVal = alternateStep.apply(eval.selectedRoute());
            return new PivotExecutionResult<>(eval, altVal, 0, 1);
        }
        T primVal = primaryStep == null ? null : primaryStep.get();
        return new PivotExecutionResult<>(eval, primVal, primaryStep == null ? 0 : 1, 0);
    }

    /**
     * Derives server-owned fallback trace facts when no mid-flight retriever policy ran,
     * requiring verified promotion/citation gates before claiming EVIDENCE_READY.
     */
    public static void populateVerifiedFallbackFacts(
            Map<String, Object> observedTrace,
            int finalPublicCount,
            boolean ragUsed,
            long elapsedMs) {
        if (observedTrace == null || observedTrace.containsKey("timeBudget.policy.decision")) {
            return;
        }
        TimeBudget activeBudget = TimeBudgetContext.get();
        String overallState = Objects.toString(observedTrace.get("chat.subsystem.overallState"), "");
        String terminalCause = Objects.toString(observedTrace.get("chat.run.terminalCause"), "");
        String primaryFailure = Objects.toString(observedTrace.get("llm.gateway.primaryFailureClass"), "");
        Long remaining = activeBudget == null ? null : activeBudget.remainingMillis();
        boolean canReturnPartial = finalPublicCount > 0 && Boolean.TRUE.equals(observedTrace.get("finalAnswer.releaseAllowed"));
        boolean explicit429 = "PROVIDER_RATE_LIMIT_429".equals(terminalCause)
                || "RATE_LIMIT_COOLDOWN".equals(primaryFailure);
        boolean authOrForbidden = Set.of("AUTH_OR_FORBIDDEN", "PROVIDER_AUTH_401", "PROVIDER_FORBIDDEN_403")
                .contains(terminalCause)
                || ("AUTH_OR_QUOTA_LIMITED".equals(overallState) && !explicit429);
        boolean fallbackRecovered = "RECOVERED_BY_FALLBACK".equals(overallState);
        String route = ragUsed ? "rag" : "direct";

        observedTrace.putIfAbsent("timeBudget.policy.elapsedMs", Math.max(0L, elapsedMs));
        if (remaining != null) {
            observedTrace.putIfAbsent("timeBudget.policy.remainingMs", remaining);
        }

        Action partialOrStop = canReturnPartial ? Action.RETURN_PARTIAL : Action.STOP;
        UserNoticeCode budgetNotice = canReturnPartial ? UserNoticeCode.BUDGET_REACHED_PARTIAL : UserNoticeCode.NONE;
        if ("USER_CANCELLED".equals(terminalCause)) {
            recordTerminalDecision(observedTrace, Action.STOP, CauseClass.USER_CANCELLED,
                    "user_cancelled", UserNoticeCode.NONE, route);
        } else if ("LATE_AFTER_DEADLINE".equals(terminalCause)) {
            recordTerminalDecision(observedTrace, Action.STOP, CauseClass.LATE_AFTER_DEADLINE,
                    "late_response_quarantined", UserNoticeCode.NONE, route);
        } else if ("LOCAL_WAIT_EXPIRED".equals(terminalCause)) {
            recordTerminalDecision(observedTrace, partialOrStop, CauseClass.LOCAL_WAIT_EXPIRED,
                    "local_wait_expired_remote_unconfirmed", budgetNotice, route);
        } else if (authOrForbidden) {
            recordTerminalDecision(observedTrace, fallbackRecovered ? Action.PIVOT : Action.STOP,
                    CauseClass.AUTH_OR_FORBIDDEN,
                    fallbackRecovered ? "auth_or_quota_pivot_alternate" : "auth_or_forbidden_stop",
                    fallbackRecovered ? UserNoticeCode.PIVOTED_EFFICIENT_ROUTE : UserNoticeCode.NONE,
                    fallbackRecovered ? "primary:fallback" : route);
        } else if (explicit429) {
            recordTerminalDecision(observedTrace, fallbackRecovered ? Action.PIVOT : partialOrStop,
                    CauseClass.PROVIDER_RATE_LIMIT_429,
                    fallbackRecovered ? "provider_429_pivot_alternate" : "provider_429_no_replay",
                    fallbackRecovered ? UserNoticeCode.PIVOTED_EFFICIENT_ROUTE : UserNoticeCode.NONE,
                    fallbackRecovered ? "primary:fallback" : route);
        } else if ("BUDGET_EXHAUSTED".equals(overallState)
                || (Long.valueOf(0L).equals(remaining) && !activeBudget.cancelled())) {
            recordTerminalDecision(observedTrace, partialOrStop, CauseClass.PARENT_BUDGET_EXHAUSTED,
                    "parent_budget_exhausted", budgetNotice, route);
        } else if (fallbackRecovered) {
            recordTerminalDecision(observedTrace, Action.PIVOT, CauseClass.NONE,
                    "fallback_route_recovered", UserNoticeCode.PIVOTED_EFFICIENT_ROUTE, "primary:fallback");
        } else if (verifiedTerminalRelease(observedTrace)) {
            if (finalPublicCount > 0
                    && Boolean.TRUE.equals(observedTrace.get("rag.evidence.promotion.evidenceGatePassed"))
                    && Boolean.TRUE.equals(observedTrace.get("rag.evidence.promotion.citationGateMinPassed"))
                    && "VERIFIED_END_TO_END".equals(observedTrace.getOrDefault("rag.lineage.status", "VERIFIED_END_TO_END"))
                    && !Boolean.TRUE.equals(observedTrace.get("selfAsk.conflict.possible"))) {
                recordTerminalDecision(observedTrace, Action.STOP, CauseClass.NONE,
                        "sufficient_verified_evidence", UserNoticeCode.EVIDENCE_READY, route);
            } else if (finalPublicCount == 0 && !ragUsed) {
                recordTerminalDecision(observedTrace, Action.STOP, CauseClass.NONE,
                        "direct_verified_answer", UserNoticeCode.NONE, route);
            }
        }
    }

    private static boolean verifiedTerminalRelease(Map<String, Object> facts) {
        Object status = facts.get("finalAnswer.verificationStatus");
        return ("pass".equals(status) || "corrected".equals(status))
                && "APPROVE".equals(facts.get("finalAnswer.releaseStatus"))
                && Boolean.TRUE.equals(facts.get("finalAnswer.releaseAllowed"))
                && !Boolean.TRUE.equals(facts.get("finalAnswer.presentationHeld"));
    }

    private static void recordTerminalDecision(Map<String, Object> facts, Action action, CauseClass cause,
            String reason, UserNoticeCode notice, String route) {
        facts.put("timeBudget.policy.decision", action.name());
        facts.put("timeBudget.policy.causeClass", cause.name());
        facts.put("timeBudget.policy.pivotReason", reason);
        if (notice != UserNoticeCode.NONE) {
            facts.put("timeBudget.policy.userNoticeCode", notice.name());
        }
        facts.put("timeBudget.policy.routePath", route);
    }

    private static Evaluation buildEval(
            Action action,
            CauseClass cause,
            String reason,
            UserNoticeCode notice,
            String selectedRoute,
            Set<String> visited,
            Input in,
            long effectiveRemaining,
            long usableRemaining,
            double netValue,
            boolean remoteConfirmed,
            boolean dupSuppressed) {
        String path = visited == null || visited.isEmpty() ? selectedRoute : String.join(":", visited);
        if (!path.matches("[a-z0-9_]+(?::[a-z0-9_]+){0,5}")) {
            path = sanitizeRouteToken(selectedRoute, "direct");
        }
        return new Evaluation(
                action,
                cause,
                reason,
                notice == null ? UserNoticeCode.NONE : notice,
                selectedRoute,
                path,
                in.elapsedMs(),
                in.budgetMs(),
                Math.max(0L, effectiveRemaining),
                in.reserveMs(),
                Math.max(0L, usableRemaining),
                in.cumulativeWorkMs(),
                round4(netValue),
                in.realizedVerifiedQuality(),
                remoteConfirmed,
                dupSuppressed);
    }

    static String sanitizeRouteToken(String raw, String fallback) {
        if (raw == null) return fallback;
        String clean = raw.trim().toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9_]+", "_").replaceAll("^_+|_+$", "");
        if (clean.isEmpty()) return fallback;
        return clean.length() > 24 ? clean.substring(0, 24) : clean;
    }

    private static double clamp01(double v) {
        if (!Double.isFinite(v)) return 0.0d;
        return Math.max(0.0d, Math.min(1.0d, v));
    }

    private static double round4(double v) {
        if (!Double.isFinite(v)) return 0.0d;
        return Math.round(v * 10_000.0d) / 10_000.0d;
    }
}
