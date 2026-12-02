package com.example.lms.dto;

import com.example.lms.search.TraceStore;
import dev.langchain4j.model.chat.response.ChatResponse;
import java.util.Map;

/** Identity of a successful provider response; requested/configured models are never evidence. */
@com.fasterxml.jackson.annotation.JsonIgnoreProperties(value = "providerUsed", allowGetters = true)
public record GenerationObservation(String observedProvider, String observedModel, String routeId,
        Integer fallbackCount, String fallbackReason, String observedReason,
        @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
        AnswerExecutionTrace executionTrace,
        @com.fasterxml.jackson.annotation.JsonIgnore Integer inputTokens,
        @com.fasterxml.jackson.annotation.JsonIgnore Integer outputTokens,
        @com.fasterxml.jackson.annotation.JsonIgnore Integer totalTokens) {
    public GenerationObservation(String observedProvider, String observedModel, String routeId,
            Integer fallbackCount, String fallbackReason, String observedReason) {
        this(observedProvider, observedModel, routeId, fallbackCount, fallbackReason, observedReason,
                null, null, null, null);
    }
    public static GenerationObservation capture(ChatResponse response, String provider, String route,
            int fallbacks, String reason) {
        String model = response == null || response.metadata() == null ? null : response.metadata().modelName();
        model = model != null && model.matches("[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}") ? model : null;
        provider = label(provider);
        route = label(route);
        var usage = response == null ? null : response.tokenUsage();
        return new GenerationObservation(provider, model, route, Math.max(0, fallbacks), label(reason),
                model == null ? "response_model_missing" : provider == null ? "response_provider_missing" : null,
                null, usage == null ? null : usage.inputTokenCount(),
                usage == null ? null : usage.outputTokenCount(), usage == null ? null : usage.totalTokenCount());
    }
    private static String label(Object value) {
        return value instanceof String s && s.matches("[A-Za-z0-9_.:-]{1,80}") ? s : null;
    }
    public static GenerationObservation current() {
        Object value = TraceStore.get("llm.call.observation");
        return value instanceof GenerationObservation observed ? observed
                : new GenerationObservation(null, null, null, null, null, "response_not_observed");
    }
    public void store() { TraceStore.putInternal("llm.call.observation", this); }
    /**
     * Wire alias of {@link #observedProvider()} so the final SSE event also
     * exposes `providerUsed` (harvested by scripts/test_model_policy.py).
     * Serialize-only: record deserialization keeps the canonical component
     * contract; never filled from requested/configured identity.
     */
    @com.fasterxml.jackson.annotation.JsonGetter("providerUsed")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    public String providerUsed() {
        return observedProvider;
    }
    public void publish() {
        TraceStore.put("observedProvider", observedProvider);
        TraceStore.put("observedModel", observedModel);
        TraceStore.put("routeId", routeId);
        TraceStore.put("fallbackCount", fallbackCount);
        TraceStore.put("fallbackReason", fallbackReason);
        TraceStore.put("observedReason", observedReason);
        TraceStore.put("inputTokens", inputTokens);
        TraceStore.put("outputTokens", outputTokens);
        TraceStore.put("totalTokens", totalTokens);
    }
    public static GenerationObservation from(Map<String, Object> trace) {
        Object model = trace.get("observedModel");
        String observed = model instanceof String s && s.matches("[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}") ? s : null;
        return new GenerationObservation(label(trace.get("observedProvider")), observed,
                label(trace.get("routeId")), trace.get("fallbackCount") instanceof Number n ? n.intValue() : null,
                label(trace.get("fallbackReason")), label(trace.get("observedReason")),
                trace.get(AnswerExecutionTrace.KEY) instanceof AnswerExecutionTrace receipt ? receipt : null,
                null, null, null);
    }
}
