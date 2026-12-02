package com.abandonware.ai.addons.budget;


public final class TimeBudgetContext {
    private static final ThreadLocal<TimeBudget> TL = new ThreadLocal<>();
    private static final ThreadLocal<Object> TL_SCOPE = new ThreadLocal<>();
    public static void set(TimeBudget tb) {
        TL.set(tb);
        TL_SCOPE.set(com.example.lms.service.chat.ChatRunExecutionContext.current());
    }
    /** Capture the bound stage reference before effective root/child selection can hide it. */
    public static TimeBudget scopedBudget() {
        if (!com.example.lms.service.chat.ChatRunExecutionContext.isAcceptedExecution()) return TL.get();
        var run = com.example.lms.service.chat.ChatRunExecutionContext.current();
        return run != null && TL_SCOPE.get() == run ? TL.get() : null;
    }
    public static TimeBudget get() {
        // A received chat/task has a separate execution owner, not an ingress deadline.
        // Accepted-task workers bind a null context; inside a bound chat run only a
        // budget set within that run is visible, never the pre-bind (ingress) value.
        if (!com.example.lms.service.chat.ChatRunExecutionContext.isAcceptedExecution()) return TL.get();
        var run = com.example.lms.service.chat.ChatRunExecutionContext.current();
        if (run == null) return null;
        TimeBudget child = scopedBudget();
        // Keep the existing explicit Focus/child visibility contract when the new policy is off.
        if (com.example.lms.service.chat.ChatRunExecutionContext.totalExecutionDeadline() == null) return child;
        TimeBudget root = com.example.lms.service.chat.ChatRunExecutionContext.requestDeadline();
        return root == null ? child : child == null || root.remainingMillis() <= child.remainingMillis()
                ? root : child;
    }
    /** Reserve only the original question deadline, then independently cap a stage child. */
    public static long capOptionalWaitMillis(long configuredMillis, long reserveMillis) {
        return capOptionalWaitMillis(configuredMillis, reserveMillis, Long.MAX_VALUE);
    }

    public static long capOptionalWaitMillis(long configuredMillis, long reserveMillis, long traceRemainingMillis) {
        TimeBudget visible = get();
        TimeBudget root = com.example.lms.service.chat.ChatRunExecutionContext.requestDeadline();
        long visibleRemaining = visible == null ? Long.MAX_VALUE : visible.remainingMillis();
        long traceRemaining = Math.max(0L, traceRemainingMillis);
        // Without an explicit question root, preserve the existing visible/trace deadline contract.
        long rootRemaining = root == null ? Math.min(visibleRemaining, traceRemaining) : root.remainingMillis();
        long reserve = Math.max(0L, reserveMillis);
        long optionalRemaining = rootRemaining == Long.MAX_VALUE ? Long.MAX_VALUE
                : rootRemaining <= reserve ? 0L : rootRemaining - reserve;
        return Math.min(Math.max(0L, configuredMillis),
                Math.min(optionalRemaining, Math.min(visibleRemaining, traceRemaining)));
    }

    public static void clear() { TL.remove(); TL_SCOPE.remove(); }
    private TimeBudgetContext() {}
}