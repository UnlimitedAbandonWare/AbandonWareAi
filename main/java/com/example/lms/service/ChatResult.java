package com.example.lms.service;

import com.example.lms.dto.RagEvidenceMetadata;
import dev.langchain4j.model.output.FinishReason;
import dev.langchain4j.model.output.TokenUsage;
import java.util.List;
import java.util.Set;

/**
 * Controller ↔ Service stable response.
 * <p>
 * Extracted from ChatService to break circular dependency between
 * ChatService and ChatWorkflow.
 */
public record ChatResult(
        String content,
        String modelUsed,
        boolean ragUsed,
        Set<String> evidence,
        List<RagEvidenceMetadata> evidenceMetadata,
        @com.fasterxml.jackson.annotation.JsonIgnore com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,
        @com.fasterxml.jackson.annotation.JsonIgnore com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult googleSearchRescue,
        @com.fasterxml.jackson.annotation.JsonIgnore List<dev.langchain4j.rag.content.Content> retainedWebEvidence,
        @com.fasterxml.jackson.annotation.JsonIgnore ProviderCompletion providerCompletion,
        @com.fasterxml.jackson.annotation.JsonIgnore boolean reusedPriorWebEvidence,
        @com.fasterxml.jackson.annotation.JsonIgnore boolean newlyVerifiedNormativeEvidence) {

    /** Observed provider metadata of the single released text completion, when proved. */
    public record ProviderCompletion(String providerResponseId, String observedModel,
            FinishReason finishReason, TokenUsage usage) {}

    public ChatResult(String content, String modelUsed, boolean ragUsed, Set<String> evidence,
            List<RagEvidenceMetadata> metadata,
            com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,
            com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult rescue,
            List<dev.langchain4j.rag.content.Content> retainedWebEvidence, ProviderCompletion providerCompletion) {
        this(content, modelUsed, ragUsed, evidence, metadata, grounding, rescue, retainedWebEvidence,
                providerCompletion, false, false);
    }

    public ChatResult(String content, String modelUsed, boolean ragUsed, Set<String> evidence,
            List<RagEvidenceMetadata> metadata,
            com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,
            com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult rescue,
            List<dev.langchain4j.rag.content.Content> retainedWebEvidence) {
        this(content, modelUsed, ragUsed, evidence, metadata, grounding, rescue, retainedWebEvidence, null);
    }

    public ChatResult(String content,String modelUsed,boolean ragUsed,Set<String> evidence,List<RagEvidenceMetadata> metadata,
            com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,
            com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult rescue) {
        this(content,modelUsed,ragUsed,evidence,metadata,grounding,rescue,List.of());
    }

    public ChatResult(String content,String modelUsed,boolean ragUsed,Set<String> evidence,List<RagEvidenceMetadata> metadata,
            com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding){this(content,modelUsed,ragUsed,evidence,metadata,grounding,null);}

    public ChatResult(String content,String modelUsed,boolean ragUsed,Set<String> evidence,List<RagEvidenceMetadata> metadata){this(content,modelUsed,ragUsed,evidence,metadata,null);}

    public ChatResult {
        retainedWebEvidence = retainedWebEvidence == null ? List.of() : List.copyOf(retainedWebEvidence);
        evidence = evidence == null ? Set.of() : evidence;
        evidenceMetadata = evidenceMetadata == null ? List.of() : List.copyOf(evidenceMetadata);
    }

    public static ChatResult of(String content, String modelUsed, boolean ragUsed) {
        return new ChatResult(content, modelUsed, ragUsed, Set.of(), List.of());
    }

    public static ChatResult of(String content, String modelUsed, boolean ragUsed, Set<String> evidence) {
        return new ChatResult(content, modelUsed, ragUsed, evidence, List.of());
    }

    public static ChatResult of(
            String content,
            String modelUsed,
            boolean ragUsed,
            Set<String> evidence,
            List<RagEvidenceMetadata> evidenceMetadata) {
        return new ChatResult(content, modelUsed, ragUsed, evidence, evidenceMetadata);
    }
}
