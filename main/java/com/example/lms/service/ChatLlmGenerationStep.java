package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.infra.resilience.NightmareBreaker;
import com.example.lms.llm.ChatGptOAuthRegistration;
import com.example.lms.llm.LlmErrorClassifier;
import com.example.lms.llm.TimedChatModelCaller;
import com.example.lms.llm.gateway.LlmGatewayFailureClassifier;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.service.chat.ChatRunExecutionContext;

import java.util.function.LongConsumer;
import java.util.function.Supplier;

/** Runs primary generation while the request holds its verified publication permission. */
final class ChatLlmGenerationStep {
    private static final String PRIMARY_STAGE = "chat-draft-primary";

    private ChatLlmGenerationStep() {}

    record Result(String draft, long completedNs) {}

    static void accountTerminal(NightmareBreaker.CallPermit permit, Throwable failure,
                                LlmResponseTerminalException terminal) {
        if (permit == null) return;
        if (terminal.failureClass().hardBreakerFailure()) {
            permit.completeFailure(NightmareBreaker.classify(failure), failure, PRIMARY_STAGE);
        } else {
            permit.completeAbandoned(PRIMARY_STAGE, terminal.reasonCode());
        }
    }

    static void accountFailure(NightmareBreaker.CallPermit permit, Throwable failure,
                               boolean budgetExhausted, boolean blank) {
        if (permit == null) return;
        var kind = NightmareBreaker.classify(failure);
        if (budgetExhausted) {
            permit.completeAbandoned(PRIMARY_STAGE, "request-budget");
        } else if (blank) {
            permit.completeBlank(PRIMARY_STAGE);
        } else if (kind == NightmareBreaker.FailureKind.INTERRUPTED) {
            permit.completeCancelled(failure, PRIMARY_STAGE);
        } else {
            permit.completeFailure(kind, failure, PRIMARY_STAGE);
        }
    }

    static boolean mustPropagateFailure(ChatRequestDto request, ChatRunExecutionContext run, Throwable failure) {
        return request.isStrictModelSelection()
                || run != null && (run.foldHasPublished() || run.publicHasPublished())
                || ChatGptOAuthRegistration.isRoute(request.getModel())
                || TimedChatModelCaller.isHardTimeout(failure)
                || (LlmGatewayFailureClassifier.hasNonReplayableReason(failure)
                            && !LlmGatewayFailureClassifier.isFailoverExhaustedOnly(failure))
                || "TIMEOUT".equals(LlmErrorClassifier.classify(failure).code());
    }

    static Result generate(ChatRunExecutionContext run, boolean allowStreaming,
                           Supplier<String> modelCall, LongConsumer recordLatency) throws Exception {
        return generate(run, allowStreaming, false, modelCall, recordLatency);
    }

    static Result generate(ChatRunExecutionContext run, boolean allowFoldStreaming,
                           boolean allowPublicStreaming, Supplier<String> modelCall,
                           LongConsumer recordLatency) throws Exception {
        try (var publication = run == null ? null : run.permitFoldStreaming(allowFoldStreaming);
             var publicPublication = run == null ? null : run.permitPublicStreaming(allowPublicStreaming)) {
            long startedNs = System.nanoTime();
            long completedNs;
            String draft;
            try {
                ChatRunExecutionContext.reportRagStage("answer_generation_started", "answer generation started");
                draft = modelCall.get();
            } finally {
                completedNs = System.nanoTime();
                recordLatency.accept(startedNs);
                if (run != null && run.publicStreamingRequested()) {
                    run.publicStreamTimings().forEach(com.example.lms.search.TraceStore::put);
                }
            }
            return new Result(draft, completedNs);
        }
    }
}
