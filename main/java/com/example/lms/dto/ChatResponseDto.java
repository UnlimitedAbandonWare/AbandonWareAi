package com.example.lms.dto;

import com.example.lms.infra.selection.SelectionEntropyProjection;
import com.fasterxml.jackson.annotation.JsonInclude;
import lombok.Getter;

import java.util.List;

@Getter
public class ChatResponseDto {
    public enum AnswerPersistence { PERSISTED, EPHEMERAL, FAILED, CANCELLED }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    private AnswerPersistence answerPersistence;

    public ChatResponseDto withAnswerPersistence(AnswerPersistence persistence) {
        this.answerPersistence = persistence;
        return this;
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    private AnswerExecutionTrace executionTrace;

    public ChatResponseDto withExecutionTrace(AnswerExecutionTrace trace) {
        this.executionTrace = trace;
        return this;
    }


    @JsonInclude(JsonInclude.Include.NON_NULL)
    private com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult googleSearchRescue;

    public ChatResponseDto withGoogleSearchRescue(com.example.lms.learning.gemini.GeminiGateway.SearchRescueResult result) {
        this.googleSearchRescue = result;
        return this;
    }

    @JsonInclude(JsonInclude.Include.NON_NULL)
    private Boolean answerHeld;

    public ChatResponseDto withAnswerHeld(boolean held) {
        this.answerHeld = held ? Boolean.TRUE : null;
        return this;
    }

    private final String content;
    private final Long sessionId;
    private final String modelUsed;
    private final boolean ragUsed;
    private final String answerMode;
    private final Long traceTurnId;
    private final LearningContextMetadata learningContext;
    private final List<RagEvidenceMetadata> evidence;
    private final ChatStreamEvent.PipelineSnapshot pipelineSnapshot;
    @JsonInclude(JsonInclude.Include.NON_NULL)
    private final SelectionEntropyProjection selectionEntropy;
    @JsonInclude(JsonInclude.Include.NON_NULL)
    private final GenerationTermination generationTermination;
    @JsonInclude(JsonInclude.Include.NON_NULL)
    private final String evidenceHint;
    @com.fasterxml.jackson.annotation.JsonUnwrapped
    private final GenerationObservation observation;

    /** Numeric/categorical receipt only. Provider error messages and request bodies stay private. */
    public record GenerationTermination(String status, String reason, String incompleteReason,
            String finishReason, boolean partial, boolean hasText, String responseId,
            Integer inputTokens, Integer outputTokens, Integer totalTokens, String providerCode) {
        public static GenerationTermination from(com.example.lms.llm.gateway.LlmResponseTerminalException terminal) {
            return from(terminal, terminal.partialText());
        }

        private static GenerationTermination from(com.example.lms.llm.gateway.LlmResponseTerminalException terminal,
                String visibleText) {
            var metadata = terminal.metadata();
            var usage = metadata.tokenUsage();
            boolean hasText = visibleText != null && !visibleText.isBlank();
            return new GenerationTermination(terminal.status(), terminal.reasonCode(), terminal.incompleteReason(),
                    metadata.finishReason() == null ? null : metadata.finishReason().name(),
                    "incomplete".equals(terminal.status()) && hasText, hasText, metadata.id(),
                    usage == null ? null : usage.inputTokenCount(), usage == null ? null : usage.outputTokenCount(),
                    usage == null ? null : usage.totalTokenCount(), terminal.providerCode());
        }
    }

    public static ChatResponseDto terminal(com.example.lms.llm.gateway.LlmResponseTerminalException terminal,
            Long sessionId) {
        return terminal(terminal, sessionId, true);
    }

    public static ChatResponseDto terminal(com.example.lms.llm.gateway.LlmResponseTerminalException terminal,
            Long sessionId, boolean publishDraft) {
        String visibleText = publishDraft && terminal.partialText() != null ? terminal.partialText() : "";
        return new ChatResponseDto(visibleText, sessionId,
                terminal.metadata().modelName(), false, null, null, LearningContextMetadata.empty(),
                List.of(), null, null, GenerationTermination.from(terminal, visibleText));
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed) {
        this(content, sessionId, modelUsed, ragUsed, null);
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, LearningContextMetadata.empty());
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode,
                           LearningContextMetadata learningContext) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, learningContext, List.of());
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode,
                           LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, null, learningContext, evidence);
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode,
                           Long traceTurnId,
                           LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext, evidence, null);
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode,
                           Long traceTurnId,
                           LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence,
                           ChatStreamEvent.PipelineSnapshot pipelineSnapshot) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext,
                evidence, pipelineSnapshot, null);
    }

    public ChatResponseDto(String content,
                           Long sessionId,
                           String modelUsed,
                           boolean ragUsed,
                           String answerMode,
                           Long traceTurnId,
                           LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence,
                           ChatStreamEvent.PipelineSnapshot pipelineSnapshot,
                           SelectionEntropyProjection selectionEntropy) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext,
                evidence, pipelineSnapshot, selectionEntropy, (GenerationTermination) null);
    }

    public ChatResponseDto(String content, Long sessionId, String modelUsed, boolean ragUsed,
                           String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence, ChatStreamEvent.PipelineSnapshot pipelineSnapshot,
                           SelectionEntropyProjection selectionEntropy, java.util.Map<String, Object> capturedMeta) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext,
                evidence, pipelineSnapshot, selectionEntropy, null, evidenceHintFrom(capturedMeta), capturedMeta);
    }

    /** Fixed public status only; never project arbitrary trace values into the response. */
    public static String evidenceHintFrom(java.util.Map<String, Object> trace) {
        if (trace == null) {
            return null;
        }
        if (!Boolean.TRUE.equals(trace.get("finalAnswer.evidenceReleaseRequired"))) {
            Object status = trace.get("finalAnswer.releaseStatus");
            Object reason = trace.get("finalAnswer.releaseReason");
            if ("NOT_REQUIRED".equals(status)
                    || "general_background_without_verified_evidence".equals(reason)
                    || "composite_general_with_unverified_current_notice".equals(reason)) {
                return null;
            }
        }
        Object value = trace.get("guard.citation.hint");
        return value instanceof java.util.Map<?, ?> hint && "근거 없음".equals(hint.get("status"))
                ? "근거 없음" : null;
    }

    private ChatResponseDto(String content, Long sessionId, String modelUsed, boolean ragUsed,
                           String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence, ChatStreamEvent.PipelineSnapshot pipelineSnapshot,
                           SelectionEntropyProjection selectionEntropy, GenerationTermination generationTermination) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext,
                evidence, pipelineSnapshot, selectionEntropy, generationTermination, null);
    }

    private ChatResponseDto(String content, Long sessionId, String modelUsed, boolean ragUsed,
                           String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence, ChatStreamEvent.PipelineSnapshot pipelineSnapshot,
                           SelectionEntropyProjection selectionEntropy, GenerationTermination generationTermination,
                           String evidenceHint) {
        this(content, sessionId, modelUsed, ragUsed, answerMode, traceTurnId, learningContext,
                evidence, pipelineSnapshot, selectionEntropy, generationTermination, evidenceHint,
                com.example.lms.search.TraceStore.getAll());
    }

    private ChatResponseDto(String content, Long sessionId, String modelUsed, boolean ragUsed,
                           String answerMode, Long traceTurnId, LearningContextMetadata learningContext,
                           List<RagEvidenceMetadata> evidence, ChatStreamEvent.PipelineSnapshot pipelineSnapshot,
                           SelectionEntropyProjection selectionEntropy, GenerationTermination generationTermination,
                           String evidenceHint, java.util.Map<String, Object> capturedMeta) {
        this.content = content;
        this.sessionId = sessionId;
        this.modelUsed = modelUsed;
        this.ragUsed = ragUsed;
        this.answerMode = answerMode;
        this.traceTurnId = traceTurnId == null ? null : Math.max(0L, traceTurnId);
        this.learningContext = learningContext == null ? LearningContextMetadata.empty() : learningContext;
        this.evidence = evidence == null ? List.of() : List.copyOf(evidence);
        this.pipelineSnapshot = pipelineSnapshot;
        this.selectionEntropy = selectionEntropy;
        this.generationTermination = generationTermination;
        this.evidenceHint = evidenceHint;
        this.observation = GenerationObservation.from(capturedMeta == null ? java.util.Map.of() : capturedMeta);
    }
}
