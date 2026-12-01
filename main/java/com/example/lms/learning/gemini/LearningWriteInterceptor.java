package com.example.lms.learning.gemini;

import com.example.lms.dto.learning.LearningEvent;
import com.example.lms.service.MemoryReinforcementService;
import com.example.lms.trace.SafeRedactor;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.slf4j.LoggerFactory;
import org.slf4j.Logger;



/**
 * Intercepts the chat pipeline after fact verification to trigger knowledge
 * curation and reinforcement before writing to long-term memory. This class
 * invokes Gemini curation through the GeminiCurationService and falls back
 * to memory reinforcement in case the curation yields no delta.
 */
@Component
@RequiredArgsConstructor
public class LearningWriteInterceptor {
    private static final Logger log = LoggerFactory.getLogger(LearningWriteInterceptor.class);

    private final GeminiCurationService curationService;
    private final MemoryReinforcementService memorySvc;

    @Value("${abandonware.learning.min-score:${ABNADON_LEARNING_MIN_SCORE:0.75}}")
    private double minScore;

    /** The same score admission as ingest(), captured without calling curation or storage. */
    public com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval finalizedApproval(double score) {
        if (!Double.isFinite(score) || !Double.isFinite(minScore)) return null;
        double bounded = Math.max(0.0, Math.min(1.0, score));
        if (bounded < minScore) return null;
        return new com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval(
                bounded, curationService.finalizedApproval());
    }
    private boolean finalizedEligible(com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval approval) {
        return approval != null && Double.isFinite(minScore) && approval.score() >= minScore;
    }
    public com.example.lms.dto.learning.KnowledgeDelta prepareFinalized(
            com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval approval,
            String sessionId, String question, String answer) {
        return prepareFinalized(approval, sessionId, question, answer, null);
    }
    public com.example.lms.dto.learning.KnowledgeDelta prepareFinalized(
            com.example.lms.service.understanding.DeferredUnderstandingTask.LearningApproval approval,
            String sessionId, String question, String answer, String verifiedChatOwner) {
        if (!finalizedEligible(approval)) return new com.example.lms.dto.learning.KnowledgeDelta(
                java.util.List.of(), java.util.List.of(), java.util.List.of(), java.util.List.of(), java.util.List.of());
        LearningEvent event = new LearningEvent(sessionId, question, answer,
                java.util.List.of(), java.util.List.of(), 0.0, 0.0);
        return verifiedChatOwner == null ? curationService.prepareFinalized(event, approval.curation())
                : curationService.prepareFinalized(event, approval.curation(), verifiedChatOwner);
    }
    /** No fail-soft SQL catch here: effect, receipt and job completion share the caller transaction. */
    public void projectFinalized(com.example.lms.service.understanding.DeferredUnderstandingTask.FinalizedMemoryTask task,
            com.example.lms.dto.learning.KnowledgeDelta prepared) {
        if (!finalizedEligible(task.learning()) || task.learning().curation() == null) return;
        curationService.projectFinalized(prepared, task.learning().curation());
    }
    /** SQL effects only; the pre-commit hook owns KB/vector projection. */
    public void applyFinalized(com.example.lms.service.understanding.DeferredUnderstandingTask.FinalizedMemoryTask task,
            com.example.lms.dto.learning.KnowledgeDelta prepared, String question, String answer) {
        var approval = task.learning();
        if (!finalizedEligible(approval)) return;
        if (approval.curation() != null) {
            var accepted = curationService.acceptedFinalized(prepared, approval.curation());
            for (var snippet : accepted.memories()) {
                double score = Math.max(0.0, Math.min(1.0, snippet.confidence()));
                if (score >= approval.curation().minConfidence())
                    memorySvc.reinforceFinalizedLocal(task, question, snippet.text(), "ASSISTANT", score, null);
            }
        }
        memorySvc.reinforceFinalizedLocal(task, question, answer, "ASSISTANT", approval.score(), null);
    }

    /**
     * Ingest a chat turn for learning. The session identifier and user query
     * are passed along to associate the new knowledge with the correct session.
     *
     * @param sessionId session key used in ChatService (e.g. "chat-123")
     * @param query     the user's question
     * @param answer    the final verified answer
     * @param score     confidence score for memory reinforcement (0.0 ~ 1.0)
     */
    public void ingest(String sessionId, String query, String answer, double score) {
        if (answer == null || answer.isBlank()) {
            return;
        }
        if (!Double.isFinite(score)) {
            log.debug("Learning write skipped non-finite score");
            return;
        }
        double boundedScore = Math.max(0.0, Math.min(1.0, score));
        if (boundedScore < minScore) {
            log.debug("Learning write skipped score={} minScore={}", boundedScore, minScore);
            return;
        }
        try {
            LearningEvent event = new LearningEvent(
                    sessionId == null ? "" : sessionId,
                    query == null ? "" : query,
                    answer,
                    java.util.List.of(),
                    java.util.List.of(),
                    0.0,
                    0.0
            );
            // First, attempt to curate and integrate structured knowledge
            curationService.ingest(event);
        } catch (Exception e) {
            log.debug("Learning ingestion failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(e)), messageLength(e));
        }
        // Always reinforce with the raw answer to maintain long-term memory
        try {
            memorySvc.reinforceWithSnippet(
                    sessionId,
                    query,
                    answer,
                    "ASSISTANT",
                    boundedScore
            );
        } catch (Throwable t) {
            log.debug("Memory reinforcement failed. errorHash={} errorLength={}",
                    SafeRedactor.hashValue(messageOf(t)), messageLength(t));
        }
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }
}
