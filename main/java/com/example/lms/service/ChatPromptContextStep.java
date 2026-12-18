package com.example.lms.service;

import ai.abandonware.nova.orch.compress.DynamicContextCompressor.PromptContextComposition;
import com.example.lms.domain.enums.AnswerMode;
import com.example.lms.domain.enums.MemoryMode;
import com.example.lms.domain.enums.VisionMode;
import com.example.lms.guard.ConversationFrameV1;
import com.example.lms.guard.GuardProfile;
import com.example.lms.guard.InteractionEvidencePolicy;
import com.example.lms.learning.context.RagLearningSupportContext;
import com.example.lms.prompt.PromptContext;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.service.verbosity.VerbosityProfile;
import dev.langchain4j.rag.content.Content;

import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Function;

/** Assembles the typed context before attachments and attributed evidence are resolved. */
final class ChatPromptContextStep {
    private ChatPromptContextStep() {}

    record Turn(String question, String confirmedSubject, String lastAnswer, String history,
                List<ChatHistoryService.RecentHistoryTurn> recentHistoryTurns, boolean topicMemoryScoped,
                Map<String, String> responsePreferences, ChatConversationContext conversation,
                ConversationFrameV1 frame) {}

    record Evidence(boolean retrievalEnabled, List<Content> web, List<Content> vector,
                    String memory, Map<String, Set<String>> interactionRules,
                    RagLearningSupportContext learning, PromptContextComposition refinement) {}

    record Policy(String intent, String domain, String subject,
                  InteractionEvidencePolicy.Decision interaction, VerbosityProfile verbosity,
                  List<String> sections, QueryDomain queryDomain, GuardProfile guard,
                  VisionMode vision, AnswerMode answer, MemoryMode memory,
                  boolean unresolvedEntityIdentity, String unresolvedEntityName, boolean generalBackgroundAllowed) {}

    static PromptContext.Builder assemble(Turn turn, Evidence evidence, Policy policy,
                                          Function<String, String> traceText,
                                          Function<String, Double> traceNumber) {
        var conversation = turn.conversation();
        var verbosity = policy.verbosity();
        var refinement = evidence.refinement();
        // Retrieval rewrites can expand search terms without changing the user question.
        return PromptContext.builder()
                .userQuery(turn.question())
                .systemInstruction(turn.confirmedSubject() == null ? null
                        : "Confirmed primary subject: %s. Preserve it throughout the answer. "
                                .formatted(turn.confirmedSubject())
                        + "Other names may be teammates or comparison subjects when relevant. "
                        + "If supporting evidence is insufficient, state the gap without assuming a different identity.")
                // Supplied recent turns are already emitted as role messages.
                .lastAssistantAnswer(conversation.present() ? null : turn.lastAnswer())
                .history(conversation.present() ? "" : turn.history())
                .recentHistoryTurns(turn.recentHistoryTurns())
                .topicMemoryScoped(turn.topicMemoryScoped())
                .responsePreferences(turn.responsePreferences())
                .conversationScope(conversation.scope())
                .focusAnswerLengthChars(conversation.focusAnswerLengthChars())
                .focusAnswerInstruction(conversation.surfaceAnswerInstruction())
                .focusNativeGoogleSearch(conversation.present()
                        && conversation.focusGoogleSearchAllowed() && conversation.requireNativeGoogleSearch())
                .intent(policy.intent())
                .domain(policy.domain())
                .subject(policy.subject())
                .unresolvedEntityIdentity(policy.unresolvedEntityIdentity())
                .unresolvedEntityName(policy.unresolvedEntityName())
                .generalBackgroundAllowed(policy.generalBackgroundAllowed())
                .ragEnabled(evidence.retrievalEnabled())
                // A null list means disabled. An empty list means enabled with zero results.
                .web(evidence.web())
                .rag(evidence.vector())
                .memory(evidence.memory())
                .interactionRules(evidence.interactionRules())
                .interactionPolicyDecision(policy.interaction())
                .conversationFrame(turn.frame())
                .verbosityHint(verbosity.hint())
                .audience(switch (Objects.toString(verbosity.audience(), "")) {
                    case "dev", "pm", "enduser" -> verbosity.audience();
                    default -> null;
                })
                .minWordCount(verbosity.minWordCount())
                .targetTokenBudgetOut(verbosity.targetTokenBudgetOut())
                .sectionSpec(policy.sections())
                .citationStyle("inline")
                .queryDomain(policy.queryDomain())
                .guardProfile(policy.guard())
                .visionMode(policy.vision())
                .answerMode(policy.answer())
                .memoryMode(policy.memory())
                .resourceTier(traceText.apply("resource.tier"))
                .resourceValueScore(traceNumber.apply("resource.valueScore"))
                .resourceOptimismScore(traceNumber.apply("resource.optimismScore"))
                .resourceRiskAdjustedConfidence(traceNumber.apply("resource.riskAdjustedConfidence"))
                .resourceRewriteTemperature(traceNumber.apply("resource.rewriteTemperature"))
                .resourceSearchRangeMultiplier(traceNumber.apply("resource.searchRangeMultiplier"))
                .learningRole(evidence.learning().actorRole())
                .learningSignals(evidence.learning().contextSignals())
                .learningContextSummary(evidence.learning().contextSummary())
                .contextRefinementSummary(refinement == null ? null : refinement.contextRefinementSummary())
                .contextRefinementSignals(refinement == null ? null : refinement.contextRefinementSignals());
    }
}
