package com.example.lms.g2.agent.cli;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.g2.agent.G2AgentAnswerPipeline;
import com.example.lms.g2.agent.G2AnswerBudget;
import java.time.Duration;
import org.springframework.stereotype.Component;

/** Last-resort adapter preserving the existing admitted owner/model DTO and pipeline fallback. */
@Component
public final class ApiPipelineBackend implements G2CliBackend {
    private final G2AgentAnswerPipeline pipeline;

    /** No API work happens until answer is called after admission. */
    public ApiPipelineBackend(G2AgentAnswerPipeline pipeline) { this.pipeline = pipeline; }

    @Override public String id() { return "api"; }
    @Override public Health probe() { return new Health(true, "pipeline_available"); }

    @Override public Answer answer(Turn turn, Duration timeout) {
        return answer(turn, timeout, new ChatRequestDto());
    }

    Answer answer(Turn turn, Duration timeout, ChatRequestDto admitted) {
        return answer(turn, timeout, admitted, null);
    }

    Answer answer(Turn turn, Duration timeout, ChatRequestDto admitted,
            com.example.lms.device.DeviceSurfaceProfile surface) {
        var request = admitted.toBuilder().build();
        request.setMessage(turn.question());
        request.setHistory(turn.recent().stream()
                .map(message -> new ChatRequestDto.Message(message.role(), message.content())).toList());
        TimeBudget previous = TimeBudgetContext.get();
        long remaining = Math.max(0, timeout.toMillis());
        if (previous != null) remaining = Math.min(remaining, previous.remainingMillis());
        TimeBudgetContext.set(new TimeBudget(remaining));
        long started = System.nanoTime();
        try {
            var result = surface != null ? pipeline.answer(request, surface) : pipeline.answer(request);
            if (result == null || result.content() == null || result.content().isBlank()) return fallback();
            return new Answer(result.content(), id(), result.modelUsed(),
                    (System.nanoTime() - started) / 1_000_000, result.fallbackReason(), result.usedEvidenceIds(),
                    result.recallContent());
        } finally {
            if (previous == null) TimeBudgetContext.clear(); else TimeBudgetContext.set(previous);
        }
    }

    /** Uses the pipeline's own safe fallback text without starting another provider attempt. */
    public static Answer fallback() {
        return new Answer(G2AnswerBudget.fallbackText(""), "api", "g2-fallback", 0,
                "all_backends_failed", java.util.List.of());
    }
}
