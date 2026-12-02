package com.example.lms.g2.fast;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;

import java.time.Duration;
import java.util.Objects;

/**
 * Large-LLM fallback stage for the G2 fast path (target 1-5s).
 * <p>Same role as the deployed {@code ApiPipelineBackend}: delegate to the existing
 * grounded {@link G2AgentAnswerPipeline} so the fallback answer keeps the G2 answer
 * contract (60-600 chars, short lines, Korean honorifics). The pipeline already
 * honors a caller {@code TimeBudget}. The adapter binds the remaining fallback
 * allowance without extending a parent deadline, then restores the caller's
 * context. Cancellation remains cooperative for work already in flight.</p>
 */
public interface FallbackLlmClient {

    /**
     * Produce a fallback answer for {@code question} within {@code budget}.
     * Implementations return {@code null} or blank on any failure — they never
     * throw provider details to the caller.
     */
    String answer(String question, Duration budget);

    /** Stable identifier for diagnostics (never a raw model credential). */
    String modelName();

    /** Fallback that never answers (used when no pipeline bean is available). */
    static FallbackLlmClient none() {
        return new FallbackLlmClient() {
            @Override public String answer(String question, Duration budget) { return null; }
            @Override public String modelName() { return "none"; }
        };
    }

    /**
     * Adapter over the existing grounded pipeline. Construction does no provider
     * work; the call reuses the pipeline's own evidence/generation budgets.
     */
    static FallbackLlmClient pipeline(G2AgentAnswerPipeline pipeline) {
        Objects.requireNonNull(pipeline, "pipeline");
        return new FallbackLlmClient() {
            @Override
            public String answer(String question, Duration budget) {
                if (question == null || question.isBlank() || budget == null) return null;
                long allowanceMillis;
                try {
                    allowanceMillis = budget.toMillis();
                } catch (ArithmeticException invalidBudget) {
                    return null;
                }
                if (allowanceMillis <= 0L) return null;
                TimeBudget previous = TimeBudgetContext.scopedBudget();
                TimeBudget parent = TimeBudgetContext.get();
                TimeBudget stage = parent == null ? new TimeBudget(allowanceMillis)
                        : parent.cappedTo(allowanceMillis);
                if (stage.expired()) return null;
                TimeBudgetContext.set(stage);
                try {
                    var dto = new ChatRequestDto();
                    dto.setMessage(question);
                    var result = pipeline.answer(dto);
                    String content = result == null ? null : result.content();
                    return content == null || content.isBlank() ? null : content;
                } catch (RuntimeException unavailable) {
                    return null;
                } finally {
                    if (previous == null) TimeBudgetContext.clear();
                    else TimeBudgetContext.set(previous);
                }
            }
            @Override public String modelName() { return "g2-grounded-pipeline"; }
        };
    }
}
