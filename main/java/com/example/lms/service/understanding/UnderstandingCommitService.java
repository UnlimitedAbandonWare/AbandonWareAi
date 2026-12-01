package com.example.lms.service.understanding;

import com.example.lms.jobs.JobService;
import com.example.lms.service.ChatHistoryService;
import com.example.lms.service.MemoryReinforcementService;
import com.example.lms.service.chat.interceptor.UnderstandAndMemorizeInterceptor;
import com.example.lms.service.rag.graph.GeneralGraphSourceAuthority;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.*;
import java.util.function.Function;

/** UNDERSTANDING T3 uses the established source owner and the same chat/job transaction. */
@Service
public class UnderstandingCommitService {
    @org.springframework.beans.factory.annotation.Value("${abandonware.understanding.deferred.enabled:false}")
    private boolean deferredEnabled;
    @org.springframework.beans.factory.annotation.Autowired
    private AnswerUnderstandingService understanding;
    @org.springframework.beans.factory.annotation.Autowired
    private UnderstandAndMemorizeInterceptor legacy;
    @org.springframework.beans.factory.annotation.Autowired
    private com.example.lms.learning.gemini.LearningWriteInterceptor finalizedLearning;
    private final JobService jobs;
    private final GeneralGraphSourceAuthority sources;
    private final ChatHistoryService history;
    private final UnderstandingReceiptRepository receipts;
    private final MemoryReinforcementService memory;
    private final ObjectMapper mapper;
    private final TransactionTemplate transactions;
    public UnderstandingCommitService(JobService jobs, GeneralGraphSourceAuthority sources, ChatHistoryService history,
            UnderstandingReceiptRepository receipts, MemoryReinforcementService memory, ObjectMapper mapper,
            PlatformTransactionManager transactionManager) {
        this.jobs = jobs; this.sources = sources; this.history = history;
        this.receipts = receipts; this.memory = memory; this.mapper = mapper;
        this.transactions = new TransactionTemplate(transactionManager);
    }

    /** Request-local approval; never serialized to a job, trace, or public response. */
    public record Intent(com.example.lms.service.rag.graph.GeneralGraphScope scope,
            com.example.lms.assist.MemoryEvidence user, long userId, String originalRunId,
            String question, String answer, com.example.lms.guard.GuardProfile guardProfile,
            com.example.lms.domain.enums.MemoryMode memoryMode, String modelId, long budgetMillis,
            FinalizedApproval finalized, boolean understandingDeferred) {
        public Intent(com.example.lms.service.rag.graph.GeneralGraphScope scope,
                com.example.lms.assist.MemoryEvidence user, long userId, String originalRunId,
                String question, String answer, com.example.lms.guard.GuardProfile profile,
                com.example.lms.domain.enums.MemoryMode mode, String modelId, long budgetMillis) {
            this(scope, user, userId, originalRunId, question, answer, profile, mode, modelId, budgetMillis, null, true);
        }
        @Override public String toString() { return "UnderstandingIntent[redacted]"; }
    }
    public record FinalizedApproval(java.util.List<DeferredUnderstandingTask.FinalizedWrite> writes,
            DeferredUnderstandingTask.LearningApproval learning, boolean requestUnderstanding) {
        public FinalizedApproval { writes = java.util.List.copyOf(writes); }
        @Override public String toString() { return "FinalizedApproval[redacted]"; }
    }
    public record TranscriptPlan(Intent intent, boolean deferred, com.example.lms.dto.answer.AnswerUnderstanding fallback,
            FinalizedApproval finalized) {
        public TranscriptPlan(Intent intent, boolean deferred, com.example.lms.dto.answer.AnswerUnderstanding fallback) {
            this(intent, deferred, fallback, null);
        }
        @Override public String toString() { return "UnderstandingTranscriptPlan[redacted]"; }
    }

    /** All eligibility checks precede skipping F01-A. This method never calls a provider. */
    public boolean stageDeferred(com.example.lms.service.chat.ChatRunExecutionContext run,
            com.example.lms.service.rag.graph.GeneralGraphScope scope, String question, String approvedAnswer,
            com.example.lms.guard.GuardProfile profile, com.example.lms.domain.enums.MemoryMode mode,
            boolean memorySaveAllowed, boolean requestEnabled) {
        if (!deferredEnabled || understanding == null || !understanding.isEnabled() || !requestEnabled
                || !memorySaveAllowed || !memory.understandingMemoryApproved()
                || profile == null || profile == com.example.lms.guard.GuardProfile.PROFILE_FREE
                || profile == com.example.lms.guard.GuardProfile.WILD
                || mode != com.example.lms.domain.enums.MemoryMode.FULL
                || scope == null || !scope.memoryEnabled() || run == null || !run.belongsToSession(scope.sessionId())
                || run.persistedUserMessageId() == null || question == null || approvedAnswer == null
                || approvedAnswer.isBlank() || !jobs.derivedReady(JobService.UNDERSTANDING_TYPE)) return false;
        long userId = run.persistedUserMessageId();
        var source = transactions.execute(tx -> sources.source(scope, userId));
        if (source == null || source.isEmpty() || !"USER".equals(source.get().sourceRole())
                || !question.equals(source.get().text())) return false;
        String model = understanding.configuredModelId();
        long budget = understanding.configuredBudgetMillis();
        if (model == null || model.isBlank() || budget <= 0) return false;
        return run.rememberUnderstandingIntent(new Intent(scope, source.get(), userId, run.clientToken(),
                question, approvedAnswer, profile, mode, model, budget));
    }

    /** Called before the transcript gate. A mapping/store failure may fall back only before admission. */
    public TranscriptPlan prepareTranscript(com.example.lms.service.chat.ChatRunExecutionContext run,
            String persistedAnswer, boolean held) {
        Intent intent = run == null ? null : run.understandingIntent().orElse(null);
        if (intent == null) return null;
        if (intent.finalized() != null) {
            if (held) return new TranscriptPlan(intent, false, null, null);
            boolean defer = intent.understandingDeferred() && intent.answer().equals(persistedAnswer)
                    && jobs.derivedReady(JobService.UNDERSTANDING_TYPE);
            if (!defer && TransactionSynchronizationManager.isActualTransactionActive())
                throw new IllegalStateException("understanding_fallback_compute_in_transaction");
            var fallback = defer || !intent.finalized().requestUnderstanding() ? null
                    : legacy.prepare(intent.question(), intent.answer(), true);
            return new TranscriptPlan(intent, defer, fallback, intent.finalized());
        }
        if (held) return new TranscriptPlan(intent, false, null);
        if (intent.answer().equals(persistedAnswer) && jobs.derivedReady(JobService.UNDERSTANDING_TYPE))
            return new TranscriptPlan(intent, true, null);
        if (TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("understanding_fallback_compute_in_transaction");
        return new TranscriptPlan(intent, false, legacy.prepare(intent.question(), intent.answer(), true));
    }

    /** T0: assistant and durable intent commit together; any admission failure rolls back the assistant. */
    public Long persistOrigin(com.example.lms.service.chat.ChatRunExecutionContext run, long sessionId,
            String persistedAnswer, TranscriptPlan plan) {
        if (plan != null && plan.intent().finalized() != null)
            return persistFinalizedOrigin(run, sessionId, persistedAnswer, plan);
        if (plan == null) return history.appendMessageReturningId(sessionId, "assistant", persistedAnswer);
        Intent intent = plan.intent();
        if (run == null || !run.belongsToSession(sessionId) || !intent.originalRunId().equals(run.clientToken())
                || run.understandingIntent().orElse(null) != intent)
            throw new JobService.DerivedRejected();
        if (!plan.deferred()) {
            Long id = history.appendMessageReturningId(sessionId, "assistant", persistedAnswer);
            if (id == null) return null;
            legacy.commitPrepared("chat-" + sessionId, intent.question(), plan.fallback(), run);
            return id;
        }
        if (!intent.answer().equals(persistedAnswer)) throw new JobService.DerivedRejected();
        return transactions.execute(tx -> sources.withCurrentSource(intent.scope(), intent.user(), current -> {
            if (!"USER".equals(current.sourceRole()) || !intent.question().equals(current.text()))
                throw new JobService.DerivedRejected();
            Long assistantId = history.appendMessageStrictReturningId(sessionId, "assistant", persistedAnswer);
            if (assistantId == null) throw new IllegalStateException("understanding_origin_unconfirmed");
            var assistant = sources.source(intent.scope(), assistantId).orElseThrow(JobService.DerivedRejected::new);
            if (!"ASSISTANT".equals(assistant.sourceRole()) || !persistedAnswer.equals(assistant.text()))
                throw new JobService.DerivedRejected();
            var task = new DeferredUnderstandingTask(1, intent.originalRunId(), intent.scope().ownerNamespace(),
                    sessionId, intent.scope().channel(), intent.scope().consentEpoch(), intent.userId(),
                    current.sourceRevision(), assistantId, assistant.sourceRevision(), "UNDERSTANDING",
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.question()),
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.answer()),
                    intent.guardProfile(), intent.memoryMode(), true, true, true, intent.modelId(), intent.budgetMillis());
            jobs.enqueueDerivedOnce(task, task.identity(), task.admissionKey(), task.requestFingerprint());
            return assistantId;
        }).orElseThrow(JobService.DerivedRejected::new));
    }
    private <T> T withSources(DeferredUnderstandingTask task, Function<GeneralGraphSourceAuthority.SourcePair,T> action) {
        return sources.withCurrentSourcePair(task.ownerNamespace(), task.sessionId(), task.consentEpoch(),
                task.userMessageId(), task.userRevision(), task.assistantMessageId(), task.assistantRevision(), pair -> {
                    if (!task.approves(pair.user().text(), pair.assistant().text())) throw new JobService.DerivedRejected();
                    return action.apply(pair);
                }).orElseThrow(JobService.DerivedRejected::new);
    }
    /** The returned immutable text is used after this short validation transaction has ended. */
    public GeneralGraphSourceAuthority.SourcePair sourceForCompute(DeferredUnderstandingTask task) {
        return transactions.execute(tx -> withSources(task, pair -> pair));
    }
    private static void requireTransaction() {
        if (!TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("understanding_commit_transaction_required");
    }
    public boolean cancelRun(String ownerNamespace, long sessionId, String originalRunId) {
        boolean understanding = jobs.cancelDerivedRun(ownerNamespace, sessionId, originalRunId);
        boolean finalized = jobs.runsPersistedJobs()
                && jobs.cancelDerivedRun(JobService.FINALIZED_MEMORY_TYPE, ownerNamespace, sessionId, originalRunId);
        return understanding || finalized;
    }
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean recover(JobService.DerivedClaim claim, DeferredUnderstandingTask task) {
        requireTransaction();
        return withSources(task, pair -> {
            jobs.requireDerivedLease(claim); // session -> both messages -> job -> receipt
            if (receipts.findPersisted(task).isEmpty()) return false;
            jobs.completeDerived(claim);
            return true;
        });
    }
    @Transactional(propagation = Propagation.MANDATORY)
    public void commit(JobService.DerivedClaim claim, DeferredUnderstandingTask task, AnswerUnderstandingService.Outcome outcome) {
        requireTransaction();
        if (outcome == null || outcome.value() == null
                || !(outcome.kind() == AnswerUnderstandingService.OutcomeKind.PROVIDER
                    || outcome.kind() == AnswerUnderstandingService.OutcomeKind.HEURISTIC_FALLBACK)
                || UnderstandAndMemorizeInterceptor.renderForMemory(outcome.value()).isBlank())
            throw new JobService.DerivedRejected();
        final String json;
        try { json = mapper.writeValueAsString(outcome.value()); }
        catch (com.fasterxml.jackson.core.JsonProcessingException invalid) { throw new JobService.DerivedRejected(); }
        withSources(task, pair -> {
            jobs.requireDerivedLease(claim);
            if (receipts.findPersisted(task).isPresent()) {
                jobs.completeDerived(claim);
                return true;
            }
            Long usumId = history.appendMessageStrictReturningId(task.sessionId(), "system",
                    UnderstandAndMemorizeInterceptor.USUM_META_PREFIX + json);
            if (usumId == null) throw new IllegalStateException("understanding_usum_unconfirmed");
            receipts.insert(task, claim, usumId, json);
            memory.reinforceUnderstandingLocal(task, pair.user().text(),
                    UnderstandAndMemorizeInterceptor.renderForMemory(outcome.value()), outcome.value().confidence());
            jobs.completeDerived(claim);
            return true;
        });
    }

    public boolean finalizedMemoryEnabled() { return memory.finalizedMemoryEnabled(); }

    /** Request-local immutable approval only. Every actual writer is deferred until T0 has an assistant ID. */
    public boolean stageFinalized(com.example.lms.service.chat.ChatRunExecutionContext run,
            com.example.lms.service.rag.graph.GeneralGraphScope scope, String question, String approvedMemory,
            com.example.lms.guard.GuardProfile profile, com.example.lms.domain.enums.MemoryMode mode,
            boolean memorySaveAllowed, boolean requestUnderstanding,
            java.util.List<DeferredUnderstandingTask.FinalizedWrite> writes,
            DeferredUnderstandingTask.LearningApproval learning) {
        if (!memorySaveAllowed || !memory.understandingMemoryApproved() || profile == null
                || profile == com.example.lms.guard.GuardProfile.PROFILE_FREE || profile == com.example.lms.guard.GuardProfile.WILD
                || mode != com.example.lms.domain.enums.MemoryMode.FULL || scope == null || !scope.memoryEnabled()
                || run == null || !run.belongsToSession(scope.sessionId()) || run.persistedUserMessageId() == null
                || question == null || approvedMemory == null || approvedMemory.isBlank()) return false;
        if (!jobs.runsPersistedJobs() || !jobs.derivedReady(JobService.FINALIZED_MEMORY_TYPE))
            throw new IllegalStateException("finalized_memory_store_not_ready");
        long userId = run.persistedUserMessageId();
        var source = transactions.execute(tx -> sources.source(scope, userId));
        if (source == null || source.isEmpty() || !"USER".equals(source.get().sourceRole())) return false;
        boolean defer = deferredEnabled && understanding != null && understanding.isEnabled() && requestUnderstanding
                && question.equals(source.get().text()) && jobs.derivedReady(JobService.UNDERSTANDING_TYPE);
        String model = defer ? understanding.configuredModelId() : null;
        long budget = defer ? understanding.configuredBudgetMillis() : 0;
        defer = defer && model != null && !model.isBlank() && budget > 0;
        return run.rememberUnderstandingIntent(new Intent(scope, source.get(), userId, run.clientToken(),
                question, approvedMemory, profile, mode, model, budget,
                new FinalizedApproval(writes, learning, requestUnderstanding), defer));
    }

    private Long persistFinalizedOrigin(com.example.lms.service.chat.ChatRunExecutionContext run, long sessionId,
            String persistedAnswer, TranscriptPlan plan) {
        Intent intent = plan.intent();
        if (run == null || !run.belongsToSession(sessionId) || !intent.originalRunId().equals(run.clientToken())
                || run.understandingIntent().orElse(null) != intent) throw new JobService.DerivedRejected();
        // A held final projection must preserve transcript availability without creating memory work.
        if (plan.finalized() == null) return history.appendMessageReturningId(sessionId, "assistant", persistedAnswer);
        if (!memory.finalizedMemoryEnabled()) throw new JobService.DerivedRejected();
        final String legacyJson;
        try { legacyJson = plan.fallback() == null ? null : mapper.writeValueAsString(plan.fallback()); }
        catch (com.fasterxml.jackson.core.JsonProcessingException invalid) {
            throw new IllegalStateException("finalized_summary_encoding");
        }
        return transactions.execute(tx -> sources.withCurrentSource(intent.scope(), intent.user(), current -> {
            if (!"USER".equals(current.sourceRole()) || !intent.user().text().equals(current.text()))
                throw new JobService.DerivedRejected();
            Long assistantId = history.appendMessageStrictReturningId(sessionId, "assistant", persistedAnswer);
            if (assistantId == null || assistantId <= 0) throw new IllegalStateException("finalized_origin_unconfirmed");
            var assistant = sources.source(intent.scope(), assistantId).orElseThrow(JobService.DerivedRejected::new);
            if (!"ASSISTANT".equals(assistant.sourceRole()) || !persistedAnswer.equals(assistant.text()))
                throw new JobService.DerivedRejected();
            Long usumId = legacyJson == null ? null : history.appendMessageStrictReturningId(sessionId, "system",
                    UnderstandAndMemorizeInterceptor.USUM_META_PREFIX + legacyJson);
            if (legacyJson != null && (usumId == null || usumId <= 0))
                throw new IllegalStateException("finalized_usum_unconfirmed");
            var task = new DeferredUnderstandingTask.FinalizedMemoryTask(1, intent.originalRunId(),
                    intent.scope().ownerNamespace(), sessionId, intent.scope().channel(), intent.scope().consentEpoch(),
                    intent.userId(), current.sourceRevision(), assistantId, assistant.sourceRevision(), "FINALIZED_MEMORY",
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(current.text()),
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.question()),
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(persistedAnswer),
                    org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.answer()),
                    intent.question().equals(current.text()) ? null : intent.question(),
                    intent.answer().equals(persistedAnswer) ? null : intent.answer(),
                    intent.guardProfile(), intent.memoryMode(), true, true, plan.finalized().writes(),
                    plan.finalized().learning(), usumId,
                    legacyJson == null ? null : org.apache.commons.codec.digest.DigestUtils.sha256Hex(legacyJson));
            jobs.enqueueDerivedOnce(JobService.FINALIZED_MEMORY_TYPE, task, task.identity(), task.admissionKey(), task.requestFingerprint());
            if (plan.deferred()) {
                if (!intent.answer().equals(persistedAnswer)) throw new JobService.DerivedRejected();
                var f01 = new DeferredUnderstandingTask(1, intent.originalRunId(), intent.scope().ownerNamespace(),
                        sessionId, intent.scope().channel(), intent.scope().consentEpoch(), intent.userId(),
                        current.sourceRevision(), assistantId, assistant.sourceRevision(), "UNDERSTANDING",
                        org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.question()),
                        org.apache.commons.codec.digest.DigestUtils.sha256Hex(intent.answer()),
                        intent.guardProfile(), intent.memoryMode(), true, true, true, intent.modelId(), intent.budgetMillis());
                jobs.enqueueDerivedOnce(f01, f01.identity(), f01.admissionKey(), f01.requestFingerprint());
            }
            return assistantId;
        }).orElseThrow(JobService.DerivedRejected::new));
    }

    private <T> T withFinalizedSources(DeferredUnderstandingTask.FinalizedMemoryTask task,
            java.util.function.BiFunction<GeneralGraphSourceAuthority.SourcePair, String, T> action) {
        return sources.withCurrentSourcePair(task.ownerNamespace(), task.sessionId(), task.consentEpoch(),
                task.userMessageId(), task.userRevision(), task.assistantMessageId(), task.assistantRevision(), pair -> {
                    if (!task.approves(pair.user().text(), pair.assistant().text())) throw new JobService.DerivedRejected();
                    task.question(pair.user().text());
                    task.memoryText(pair.assistant().text());
                    String summary = receipts.finalizedLegacySummary(task);
                    return action.apply(pair, summary);
                }).orElseThrow(JobService.DerivedRejected::new);
    }
    public DeferredUnderstandingTask.FinalizedPrepared prepareFinalized(DeferredUnderstandingTask.FinalizedMemoryTask task) {
        if (!memory.finalizedMemoryEnabled()) throw new JobService.DerivedRejected();
        var pair = transactions.execute(tx -> withFinalizedSources(task, (sources, summary) -> sources));
        if (TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("finalized_compute_in_transaction");
        var delta = task.learning() == null
                ? new com.example.lms.dto.learning.KnowledgeDelta(java.util.List.of(), java.util.List.of(),
                    java.util.List.of(), java.util.List.of(), java.util.List.of())
                : finalizedLearning.prepareFinalized(task.learning(), "chat-" + task.sessionId(),
                    task.question(pair.user().text()), task.memoryText(pair.assistant().text()), task.ownerNamespace());
        return new DeferredUnderstandingTask.FinalizedPrepared(1, "FINALIZED_MEMORY_PREPARED", task.policyFingerprint(), delta);
    }
    @Transactional(propagation = Propagation.MANDATORY)
    public boolean recoverFinalized(JobService.DerivedClaim claim, DeferredUnderstandingTask.FinalizedMemoryTask task) {
        requireTransaction();
        return withFinalizedSources(task, (pair, summary) -> {
            jobs.requireDerivedLease(JobService.FINALIZED_MEMORY_TYPE, claim);
            if (receipts.findFinalized(task).isEmpty()) return false;
            jobs.completeDerived(JobService.FINALIZED_MEMORY_TYPE, claim);
            return true;
        });
    }
    /** The fixed prepared checkpoint is replayed for projections; source/lease validation is a separate short transaction. */
    public void projectFinalized(JobService.DerivedClaim claim, DeferredUnderstandingTask.FinalizedMemoryTask task,
            DeferredUnderstandingTask.FinalizedPrepared prepared) {
        if (TransactionSynchronizationManager.isActualTransactionActive())
            throw new IllegalStateException("finalized_projection_in_transaction");
        if (!memory.finalizedMemoryEnabled() || prepared == null
                || !task.policyFingerprint().equals(prepared.policyFingerprint())) throw new JobService.DerivedRejected();
        boolean needed = Boolean.TRUE.equals(transactions.execute(tx -> withFinalizedSources(task, (pair, summary) -> {
            jobs.requireDerivedLease(JobService.FINALIZED_MEMORY_TYPE, claim);
            return receipts.findFinalized(task).isEmpty();
        })));
        if (needed && task.learning() != null) finalizedLearning.projectFinalized(task, prepared.delta());
    }
    @Transactional(propagation = Propagation.MANDATORY)
    public void commitFinalized(JobService.DerivedClaim claim, DeferredUnderstandingTask.FinalizedMemoryTask task,
            DeferredUnderstandingTask.FinalizedPrepared prepared) {
        requireTransaction();
        if (!memory.finalizedMemoryEnabled() || prepared == null
                || !task.policyFingerprint().equals(prepared.policyFingerprint())) throw new JobService.DerivedRejected();
        withFinalizedSources(task, (pair, summaryJson) -> {
            jobs.requireDerivedLease(JobService.FINALIZED_MEMORY_TYPE, claim);
            if (receipts.findFinalized(task).isPresent()) {
                jobs.completeDerived(JobService.FINALIZED_MEMORY_TYPE, claim);
                return true;
            }
            final com.example.lms.dto.answer.AnswerUnderstanding summary;
            try { summary = summaryJson == null ? null : mapper.readValue(summaryJson, com.example.lms.dto.answer.AnswerUnderstanding.class); }
            catch (com.fasterxml.jackson.core.JsonProcessingException invalid) { throw new JobService.DerivedRejected(); }
            String question = task.question(pair.user().text());
            String answer = task.memoryText(pair.assistant().text());
            memory.withFinalizedBatch(task, () -> {
                if (task.learning() != null) finalizedLearning.applyFinalized(task, prepared.delta(), question, answer);
                for (var write : task.writes()) if ("memory.writeInterceptor".equals(write.writerId()))
                    memory.reinforceFinalizedLocal(task, question, answer, "ASSISTANT", write.score(), write.gateProfile());
                if (summary != null) memory.reinforceFinalizedLocal(task, question,
                        UnderstandAndMemorizeInterceptor.renderForMemory(summary), "UNDERSTANDING", summary.confidence(), null);
                for (var write : task.writes()) if ("memory.reinforce".equals(write.writerId()))
                    memory.reinforceFinalizedLocal(task, question, answer, "ASSISTANT", write.score(), write.gateProfile());
            });
            receipts.insertFinalized(task, claim);
            jobs.completeDerived(JobService.FINALIZED_MEMORY_TYPE, claim);
            return true;
        });
    }
}
