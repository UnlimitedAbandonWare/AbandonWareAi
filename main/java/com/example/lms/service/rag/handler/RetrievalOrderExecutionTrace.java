package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.strategy.RetrievalOrderService.Source;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Observations for a single traversal of the synchronous source handlers. */
public final class RetrievalOrderExecutionTrace {
    private static final List<Source> FIXED_ORDER = List.of(Source.WEB, Source.KG, Source.VECTOR);
    private static final ThreadLocal<List<Source>> FIXED_STARTS = new ThreadLocal<>();

    private RetrievalOrderExecutionTrace() {}

    public static RetrievalHandler observeFixed(RetrievalHandler first) {
        return (query, accumulator) -> {
            List<Source> previous = FIXED_STARTS.get();
            List<Source> starts = new ArrayList<>(FIXED_ORDER.size());
            FIXED_STARTS.set(starts);
            try {
                first.handle(query, accumulator);
            } finally {
                if (previous == null) FIXED_STARTS.remove();
                else FIXED_STARTS.set(previous);
                record("fixed_chain", FIXED_ORDER, starts, false);
            }
        };
    }

    static void fixedStart(Source source) {
        List<Source> starts = FIXED_STARTS.get();
        if (starts != null) starts.add(source);
    }

    static void record(String origin, List<Source> plan, List<Source> starts, boolean earlyStopped) {
        var receipt = Map.of("origin", origin, "plan", plan.stream().map(Source::name).toList(),
                "handlerStarts", starts.stream().map(Source::name).toList(), "earlyStopped", earlyStopped);
        try {
            TraceStore.context().compute("retrieval.order.executions", (key, prior) -> {
                var rows = prior instanceof List<?> list ? list : List.of();
                if (rows.size() >= 4) return rows;
                List<Object> next = new ArrayList<>(rows);
                next.add(receipt);
                return List.copyOf(next);
            });
        } catch (RuntimeException e) {
            RetrievalHandlerTraceSuppressions.trace("order.execution.trace", e);
        }
    }
}
