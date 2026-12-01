package com.example.lms.prompt;
import com.example.lms.search.TraceStore;
import com.example.lms.rag.model.QueryDomain;

import java.util.List;



public interface PromptBuilder {
    String build(List<PromptContext> contexts, String question);

    /** Render public preferences separately so the caller places them at user authority. */
    default String buildUserPreferences(PromptContext ctx) {
        if (ctx == null) throw new IllegalArgumentException("prompt context is required");
        if (ctx.responsePreferences().isEmpty()) return "";
        StringBuilder text = new StringBuilder("User response preferences. The current question and its explicit corrections take precedence.\n");
        for (String key : List.of("responseTone", "responseLength", "responseLanguage", "customInstructions")) {
            String value = ctx.responsePreferences().get(key);
            if (value != null && !value.isBlank()) text.append(key).append(": ").append(value).append('\n');
        }
        if ("brief".equals(ctx.responsePreferences().get("responseLength"))
                && "true".equals(ctx.responsePreferences().get("briefPolish"))) {
            text.append("Polish wording in the brief response. Preserve citations and factual qualifications, and keep the response brief.\n");
        }
        return text.toString();
    }

    // Backward-compatible single-context convenience
    default String build(PromptContext ctx) {
        if (ctx == null) {
            traceSafely("promptBuilder.nullCtx", true);
            throw new IllegalArgumentException("prompt context is required");
        }
        return build(List.of(ctx), ctx.userQuery() == null ? "" : ctx.userQuery());
    }

    /**
     * Fail-soft build for retrieval-degraded paths: an empty/null context list,
     * a builder failure (search plugin timeout etc.) or a blank result degrade
     * to a minimal question-only prompt so the request surface still answers.
     */
    default String buildOrFallback(List<PromptContext> contexts, String question) {
        String safeQuestion = question == null ? "" : question;
        try {
            String prompt = build(contexts, safeQuestion);
            if (prompt != null && !prompt.isBlank()) {
                return prompt;
            }
        } catch (RuntimeException failure) {
            traceSafely("promptBuilder.buildFailed", failure.getClass().getSimpleName());
        }
        traceSafely("promptBuilder.fallbackUsed", true);
        return "### USER QUESTION\n" + safeQuestion;
    }

    /** Diagnostic writes must never break a fail-soft path. */
    private static void traceSafely(String key, Object value) {
        try {
            TraceStore.put(key, value);
        } catch (RuntimeException traceFailure) {
        }
    }

    /** Single-context convenience for {@link #buildOrFallback(List, String)}. */
    default String buildOrFallback(PromptContext ctx) {
        if (ctx == null) {
            return buildOrFallback(List.of(), "");
        }
        return buildOrFallback(List.of(ctx), ctx.userQuery() == null ? "" : ctx.userQuery());
    }

    // Minimal instruction block for legacy callers
    default String buildInstructions(PromptContext ctx) {
        return """
                ### INSTRUCTIONS
                - Ground claims in sources when available.
                - Prefer official/academic domains.
                - Be concise and cite inline.
                """;
    }
}
