package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;

import dev.langchain4j.rag.content.Content;

import java.util.List;
import java.util.Optional;

/** Evaluates the retrieval constraints stated by the request before planning starts. */
public final class ChatInputPolicyStep {
    private ChatInputPolicyStep() {}

    record Result(String userQuery, boolean explicitNoAdditionalSearch, boolean evidenceReleaseRequired,
                  String requestedModel, boolean forceLightSearchMode, boolean ragEvidenceOnly,
                  int attachmentScopeCount, boolean evidenceScopeBound) {}

    /** Interrupted generations have no final verification. Only expose drafts on ordinary turns. */
    public static boolean permitsTerminalDraft(ChatRequestDto request, List<Content> reusedEvidence) {
        if (request == null || requiresRetainedVerification(reusedEvidence)) return false;
        var policy = evaluate(request);
        String query = policy.userQuery().stripLeading();
        String mode = Optional.ofNullable(request.getMode()).orElse("").strip();
        return !"STRICT".equalsIgnoreCase(mode)
                && com.example.lms.domain.enums.AnswerMode.fromString(mode)
                        != com.example.lms.domain.enums.AnswerMode.FACT
                && !query.regionMatches(true, 0, "/strict", 0, 7)
                && !NoEvidenceChatFallback.hasExplicitUseVerification(request)
                && !Boolean.TRUE.equals(request.getOfficialSourcesOnly())
                && !policy.evidenceReleaseRequired() && !policy.evidenceScopeBound()
                && !ChatWorkflow.isHighRiskQueryText(query)
                && !ChatWorkflow.requestsAttributedVerificationRepair(query);
    }

    /** A recap can inherit a citation requirement absent from the current question. */
    public static boolean requiresRetainedVerification(List<Content> reusedEvidence) {
        for (Content source : reusedEvidence) {
            if (source == null || source.textSegment() == null) continue;
            var metadata = source.textSegment().metadata();
            if ("true".equals(metadata.getString("verifiedNormative"))
                    || "true".equals(metadata.getString("verifiedOfficial"))) return true;
        }
        return false;
    }

    static Result evaluate(ChatRequestDto request) {
        String userQuery = Optional.ofNullable(request.getMessage()).orElse("");
        boolean explicitNoAdditionalSearch = NoEvidenceChatFallback.isExplicitNoAdditionalSearch(
                com.example.lms.gptsearch.decision.ConstraintRoutingResolver.routingInstruction(userQuery));
        boolean evidenceReleaseRequired = EvidenceNeededDirectivePolicy.requiresEvidenceNeeded(userQuery);
        String requestedModel = Optional.ofNullable(request.getModel()).orElse("");
        boolean forceLightSearchMode = request.getSearchMode() == SearchMode.FORCE_LIGHT;
        boolean ragEvidenceOnly = "evidence_only".equalsIgnoreCase(
                Optional.ofNullable(request.getRagAnswerPolicy()).orElse("").strip());
        var attachmentIds = request.getAttachmentIds();
        int attachmentScopeCount = attachmentIds == null ? 0 : attachmentIds.size();
        boolean evidenceScopeBound = !evidenceReleaseRequired
                && (ragEvidenceOnly
                        || DocumentScopeQuestionPolicy.isDocumentScopeBound(userQuery, attachmentScopeCount,
                                Boolean.TRUE.equals(request.getUseWebSearch()) && request.getSearchMode() != SearchMode.OFF));
        return new Result(userQuery, explicitNoAdditionalSearch, evidenceReleaseRequired, requestedModel,
                forceLightSearchMode, ragEvidenceOnly, attachmentScopeCount, evidenceScopeBound);
    }
}
