package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.prompt.PromptAssetService;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.SystemMessage;
import dev.langchain4j.data.message.UserMessage;
import org.springframework.util.StringUtils;

import java.util.ArrayList;
import java.util.List;
import java.util.function.Supplier;

/** Projects rendered prompt sections into ordered model messages with their original authority. */
final class ChatPromptMessageStep {
    private ChatPromptMessageStep() {}

    record Input(PromptContext context, ChatRequestDto request, String instructions, String evidence,
                 String outputPolicy, Supplier<List<ChatMessage>> history, GuardContext guardContext,
                 Supplier<UserMessage> currentQuestion) {}

    record Result(List<ChatMessage> messages, int instructionIndex, int contextIndex, GuardContext guardContext) {}

    static Result assemble(Input input, PromptBuilder promptBuilder, PromptAssetService promptAssetService,
                           String privacyBoundary) {
        var ctx = input.context();
        var llmReq = input.request();
        var gctx = input.guardContext();
        String instrTxt = input.instructions();
        String unifiedCtx = input.evidence();
        String outputPolicy = input.outputPolicy();
        var msgs = new ArrayList<ChatMessage>();
        // IMPORTANT: instruction/trait/system policies must be injected BEFORE the raw
        // context.
        // Otherwise the model may follow the context formatting first and drift from
        // the template.
        int instructionMessageIndex = -1;
        if (StringUtils.hasText(instrTxt)) {
            instructionMessageIndex = msgs.size();
            msgs.add(SystemMessage.from(instrTxt));
        }
        if (instructionMessageIndex >= 0 && ctx.conversationScope() == ChatConversationContext.Scope.DEFAULT) {
            Integer targetOutputTokens = ctx.targetTokenBudgetOut();
            if (targetOutputTokens != null && targetOutputTokens > 0) {
                TraceStore.put("prompt.targetOutputTokens", targetOutputTokens);
            }
            if (StringUtils.hasText(ctx.verbosityHint())) {
                TraceStore.put("prompt.outputDepth", ctx.verbosityHint());
            }
        }

        // ??1) Plan/Request level extra system snippets (traits + systemPrompt)
        if (promptAssetService != null) {
            String requestedSystemPrompt = llmReq.getSystemPrompt();
            String extraSys = promptAssetService.resolveSystemPromptText(requestedSystemPrompt);
            if (!StringUtils.hasText(extraSys)
                    && StringUtils.hasText(requestedSystemPrompt)) {
                traceRejectedPublicSystemPrompt(requestedSystemPrompt);
            }
            String traitSys = promptAssetService.renderTraits(llmReq.getTraits());
            if (StringUtils.hasText(extraSys)) {
                msgs.add(SystemMessage.from(extraSys));
            }
            if (StringUtils.hasText(traitSys)) {
                msgs.add(SystemMessage.from(traitSys));
            }
        }
        if (StringUtils.hasText(outputPolicy)) {
            msgs.add(SystemMessage.from(outputPolicy));
        }

        // Sensitive topic: add extra privacy boundary right before evidences.
        // (Avoid injecting this into creative/explore calls to reduce unintended
        // constraints.)
        try {
            gctx = GuardContextHolder.get();
            if (gctx != null && (gctx.isSensitiveTopic() || gctx.planBool("privacy.boundary.enforce", false))) {
                msgs.add(SystemMessage.from(privacyBoundary));
            }
        } catch (Exception ignore) { ChatWorkflowTraceSuppressions.traceSuppressed("prompt.privacyBoundaryMessage", ignore); }

        // Context (evidence) should come last among system messages.
        int conversationContextIndex=msgs.size();
        msgs.add(ctx.preparedContextPacket()==null?SystemMessage.from(unifiedCtx)
                :UserMessage.from(unifiedCtx));
        msgs.addAll(input.history().get());
        String userPreferences = promptBuilder.buildUserPreferences(ctx);
        if (!userPreferences.isBlank()) msgs.add(UserMessage.from(userPreferences));
        // The original current question remains last; rewritten queries are retrieval inputs.

        // ???ъ슜??吏덈Ц
        msgs.add(input.currentQuestion().get());
        return new Result(msgs, instructionMessageIndex, conversationContextIndex, gctx);
    }

    private static void traceRejectedPublicSystemPrompt(String requestedSystemPrompt) {
        if (!StringUtils.hasText(requestedSystemPrompt)) {
            return;
        }
        String trimmed = requestedSystemPrompt.trim();
        String reason = (trimmed.contains("\n") || trimmed.matches(".*\\s+.*"))
                ? "literal_public_rejected"
                : "asset_not_found";
        try {
            TraceStore.put("prompt.systemPrompt.rejected", true);
            TraceStore.put("prompt.systemPrompt.rejectedReason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
            TraceStore.put("prompt.systemPrompt.rejectedHash12", SafeRedactor.hash12(trimmed));
            TraceStore.put("prompt.systemPrompt.rejectedLength", trimmed.length());
        } catch (Exception ignore) {
            ChatWorkflowTraceSuppressions.traceSuppressed("prompt.systemPromptRejectionTrace", ignore);
        }
    }
}
