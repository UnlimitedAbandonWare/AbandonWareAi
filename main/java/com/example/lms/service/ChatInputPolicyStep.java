package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;

import java.util.Optional;

/** Evaluates the retrieval constraints stated by the request before planning starts. */
final class ChatInputPolicyStep {
    private ChatInputPolicyStep() {}

    record Result(String userQuery, boolean explicitNoAdditionalSearch, boolean evidenceReleaseRequired,
                  String requestedModel, boolean forceLightSearchMode, boolean ragEvidenceOnly,
                  int attachmentScopeCount, boolean evidenceScopeBound) {}

    static Result evaluate(ChatRequestDto request) {
        String userQuery = Optional.ofNullable(request.getMessage()).orElse("");
        boolean explicitNoAdditionalSearch = NoEvidenceChatFallback.isExplicitNoAdditionalSearch(userQuery);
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
