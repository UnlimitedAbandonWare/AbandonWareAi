package com.example.lms.service.understanding;

import com.example.lms.domain.enums.MemoryMode;
import com.example.lms.guard.GuardProfile;
import com.example.lms.jobs.JobService;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.commons.codec.digest.DigestUtils;
import java.util.List;

/** Versioned, immutable approval snapshot. Raw Q/A and request ThreadLocals are not persisted here. */
public record DeferredUnderstandingTask(
        int schemaVersion, String originalRunId, String ownerNamespace, long sessionId,
        String channel, long consentEpoch, long userMessageId, long userRevision,
        long assistantMessageId, long assistantRevision, String kind,
        String approvedQuestionHash, String approvedAnswerHash, GuardProfile guardProfile,
        MemoryMode memoryMode, boolean memorySaveAllowed, boolean requestUnderstanding, boolean sensitiveMemoryApproved,
        String modelId, long budgetMillis) {
    private static final ObjectMapper JSON = new ObjectMapper();
    public DeferredUnderstandingTask {
        if (schemaVersion != 1 || originalRunId == null || !originalRunId.matches("[A-Za-z0-9_-]{1,64}")
                || !digest(ownerNamespace) || sessionId <= 0 || !"GENERAL".equals(channel) || consentEpoch <= 0
                || userMessageId <= 0 || assistantMessageId <= 0 || userMessageId == assistantMessageId
                || userRevision <= 0 || assistantRevision <= 0 || !"UNDERSTANDING".equals(kind)
                || !digest(approvedQuestionHash) || !digest(approvedAnswerHash)
                || guardProfile == null || guardProfile == GuardProfile.PROFILE_FREE || guardProfile == GuardProfile.WILD
                || memoryMode != MemoryMode.FULL || !memorySaveAllowed || !requestUnderstanding || !sensitiveMemoryApproved
                || modelId == null || modelId.isBlank() || modelId.length() > 200 || budgetMillis <= 0)
            throw new IllegalArgumentException("invalid_understanding_task");
    }
    private static boolean digest(String value) { return value != null && value.matches("[a-f0-9]{64}"); }
    /** Full tuple equality is checked again when a matching hash is found. */
    public List<Object> sourceTuple() {
        return List.of(ownerNamespace, sessionId, channel, consentEpoch, userMessageId, userRevision,
                assistantMessageId, assistantRevision, kind);
    }
    public String effectKey() { return hashJson(List.of("understanding-effect-v1", sourceTuple())); }
    public String admissionKey() { return hashJson(List.of("understanding-admission-v1", originalRunId, sourceTuple())); }
    public String requestFingerprint() { return hashJson(this); }
    public JobService.DerivedIdentity identity() {
        return new JobService.DerivedIdentity(ownerNamespace, sessionId, originalRunId, effectKey());
    }
    private static String hashJson(Object value) {
        try { return DigestUtils.sha256Hex(JSON.writeValueAsBytes(value)); }
        catch (com.fasterxml.jackson.core.JsonProcessingException invalid) {
            throw new IllegalArgumentException("understanding_identity_encoding", invalid);
        }
    }
    public boolean approves(String question, String answer) {
        return question != null && answer != null && approvedQuestionHash.equals(DigestUtils.sha256Hex(question))
                && approvedAnswerHash.equals(DigestUtils.sha256Hex(answer));
    }
    @Override public String toString() { return "DeferredUnderstandingTask[v1,redacted]"; }

    /**
     * Separate internal payload: F01 above is unchanged. Overrides are only the same-turn inputs
     * already approved for these writers, omitted when the transcript is identical. They are never
     * public response/trace fields, instructions, or permission to read additional private history.
     */
    public record FinalizedMemoryTask(int schemaVersion, String originalRunId, String ownerNamespace,
            long sessionId, String channel, long consentEpoch, long userMessageId, long userRevision,
            long assistantMessageId, long assistantRevision, String kind,
            String sourceQuestionHash, String approvedQuestionHash, String approvedAnswerHash, String approvedMemoryHash,
            String questionOverride, String memoryOverride, GuardProfile guardProfile, MemoryMode memoryMode,
            boolean memorySaveAllowed, boolean sensitiveMemoryApproved, List<FinalizedWrite> writes,
            LearningApproval learning, Long legacyUsumId, String legacySummaryHash) {
        public FinalizedMemoryTask {
            writes = List.copyOf(writes == null ? List.of() : writes);
            if (schemaVersion != 1 || originalRunId == null || !originalRunId.matches("[A-Za-z0-9_-]{1,64}")
                    || !digest(ownerNamespace) || sessionId <= 0 || !"GENERAL".equals(channel) || consentEpoch <= 0
                    || userMessageId <= 0 || assistantMessageId <= 0 || userMessageId == assistantMessageId
                    || userRevision <= 0 || assistantRevision <= 0 || !"FINALIZED_MEMORY".equals(kind)
                    || !digest(sourceQuestionHash) || !digest(approvedQuestionHash) || !digest(approvedAnswerHash)
                    || !digest(approvedMemoryHash) || guardProfile == null
                    || guardProfile == GuardProfile.PROFILE_FREE || guardProfile == GuardProfile.WILD
                    || memoryMode != MemoryMode.FULL || !memorySaveAllowed || !sensitiveMemoryApproved
                    || writes.size() > 2 || (writes.isEmpty() && learning == null && legacyUsumId == null))
                throw new IllegalArgumentException("invalid_finalized_memory_task");
            if ((questionOverride == null && !sourceQuestionHash.equals(approvedQuestionHash))
                    || (questionOverride != null && !approvedQuestionHash.equals(DigestUtils.sha256Hex(questionOverride)))
                    || (memoryOverride == null && !approvedAnswerHash.equals(approvedMemoryHash))
                    || (memoryOverride != null && !approvedMemoryHash.equals(DigestUtils.sha256Hex(memoryOverride)))
                    || ((legacyUsumId == null) != (legacySummaryHash == null))
                    || (legacyUsumId != null && (legacyUsumId <= 0 || legacyUsumId == userMessageId
                        || legacyUsumId == assistantMessageId || !digest(legacySummaryHash))))
                throw new IllegalArgumentException("invalid_finalized_memory_snapshot");
            if (writes.stream().map(FinalizedWrite::writerId).distinct().count() != writes.size())
                throw new IllegalArgumentException("duplicate_finalized_writer");
        }
        public List<Object> sourceTuple() {
            return List.of(ownerNamespace, sessionId, channel, consentEpoch, userMessageId, userRevision,
                    assistantMessageId, assistantRevision, kind);
        }
        public String effectKey() { return hashJson(List.of("finalized-memory-effect-v1", sourceTuple())); }
        public String admissionKey() { return hashJson(List.of("finalized-memory-admission-v1", originalRunId, sourceTuple())); }
        public String policyFingerprint() {
            return hashJson(java.util.Arrays.asList("finalized-memory-policy-v1", sourceTuple(),
                    sourceQuestionHash, approvedQuestionHash, approvedAnswerHash, approvedMemoryHash,
                    guardProfile, memoryMode, memorySaveAllowed, sensitiveMemoryApproved,
                    writes, learning, legacyUsumId, legacySummaryHash));
        }
        public String requestFingerprint() { return hashJson(this); }
        public JobService.DerivedIdentity identity() {
            return new JobService.DerivedIdentity(ownerNamespace, sessionId, originalRunId, effectKey());
        }
        public boolean approves(String question, String answer) {
            return question != null && answer != null
                    && sourceQuestionHash.equals(DigestUtils.sha256Hex(question))
                    && approvedAnswerHash.equals(DigestUtils.sha256Hex(answer));
        }
        public String question(String sourceQuestion) {
            String value = questionOverride == null ? sourceQuestion : questionOverride;
            if (value == null || !approvedQuestionHash.equals(DigestUtils.sha256Hex(value))) throw new JobService.DerivedRejected();
            return value;
        }
        public String memoryText(String sourceAnswer) {
            String value = memoryOverride == null ? sourceAnswer : memoryOverride;
            if (value == null || !approvedMemoryHash.equals(DigestUtils.sha256Hex(value))) throw new JobService.DerivedRejected();
            return value;
        }
        @Override public String toString() { return "FinalizedMemoryTask[v1,redacted]"; }
    }
    public record FinalizedWrite(String writerId, double score,
            com.example.lms.domain.enums.MemoryGateProfile gateProfile) {
        public FinalizedWrite {
            if (!("memory.writeInterceptor".equals(writerId) || "memory.reinforce".equals(writerId))
                    || !Double.isFinite(score) || score < 0 || score > 1)
                throw new IllegalArgumentException("invalid_finalized_writer");
        }
    }
    public record CurationApproval(String modelId, long timeoutSeconds, double minConfidence) {
        public CurationApproval {
            if (modelId == null || modelId.isBlank() || modelId.length() > 200 || timeoutSeconds <= 0
                    || !Double.isFinite(minConfidence)) throw new IllegalArgumentException("invalid_curation_approval");
        }
    }
    public record LearningApproval(double score, CurationApproval curation) {
        public LearningApproval {
            if (!Double.isFinite(score) || score < 0 || score > 1)
                throw new IllegalArgumentException("invalid_learning_approval");
        }
    }
    public record FinalizedPrepared(int schemaVersion, String kind, String policyFingerprint,
            com.example.lms.dto.learning.KnowledgeDelta delta) {
        public FinalizedPrepared {
            if (schemaVersion != 1 || !"FINALIZED_MEMORY_PREPARED".equals(kind) || !digest(policyFingerprint)
                    || delta == null) throw new IllegalArgumentException("invalid_finalized_prepared");
        }
        @Override public String toString() { return "FinalizedPrepared[redacted]"; }
    }
}
