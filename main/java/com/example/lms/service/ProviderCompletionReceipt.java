package com.example.lms.service;

import ai.abandonware.nova.orch.llm.OpenAiResponsesChatModel;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import dev.langchain4j.model.chat.response.ChatResponse;

/** Classifies the existing receipt predicate without retaining provider text or changing release policy. */
final class ProviderCompletionReceipt {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(ProviderCompletionReceipt.class);

    private ProviderCompletionReceipt() {}

    static ChatResult.ProviderCompletion capture(ChatResponse response, String releasedText, boolean releaseAllowed) {
        if (!releaseAllowed || releasedText == null) return decision(null, "release_not_allowed");
        String rejection = providerRejection(response, releasedText);
        if (rejection != null) return decision(null, rejection);
        var run = ChatRunExecutionContext.current();
        var deadline = ChatRunExecutionContext.requestDeadline();
        var budget = TimeBudgetContext.scopedBudget();
        if (Thread.currentThread().isInterrupted()
                || (run != null && run.isCancellationRequested())
                || (deadline != null && (deadline.expired() || deadline.cancelled()))
                || (budget != null && (budget.expired() || budget.cancelled()))) {
            return decision(null, "request_inactive");
        }
        return decision(new ChatResult.ProviderCompletion(response.id(), response.modelName(),
                response.finishReason(), response.tokenUsage()), "accepted");
    }

    private static String providerRejection(ChatResponse response, String releasedText) {
        if (!OpenAiResponsesChatModel.hasVerifiedTextCompletion(response)) return "unverified_response";
        if (response.modelName() == null || "unknown".equalsIgnoreCase(response.modelName())) return "model_unobserved";
        if (!releasedText.strip().equals(response.aiMessage().text().strip())) return "released_text_changed";
        return null;
    }

    private static ChatResult.ProviderCompletion decision(ChatResult.ProviderCompletion receipt, String reason) {
        try {
            TraceStore.put("llm.call.providerCompletion.reason", reason);
            TraceStore.put("llm.call.providerCompletion.accepted", receipt != null);
            if (receipt == null) LOG.info("[AWX][provider-completion] reasonCode={}", reason);
        } catch (RuntimeException unavailable) {
            // fail-soft: unavailable diagnostics never change the existing receipt decision.
        }
        return receipt;
    }
}
