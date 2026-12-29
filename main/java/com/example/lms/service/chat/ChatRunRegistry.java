package com.example.lms.service.chat;

import com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.trace.SafeRedactor;
import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.stereotype.Component;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Sinks;
import reactor.core.Disposable;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.locks.ReentrantLock;
import java.util.function.LongSupplier;




/**
 * Registry for tracking in-flight chat runs.  Each chat session can have at most
 * one active run; subsequent subscribers can attach to the existing run and
 * replay buffered events.  Upon completion or cancellation the run is evicted
 * after a configurable TTL.  The underlying sink uses a replay buffer to
 * deliver all previously emitted events to late subscribers.
 */
@Component
public class ChatRunRegistry {

    private static final Logger log = LoggerFactory.getLogger(ChatRunRegistry.class);
    private static final int DEFAULT_INFLIGHT_IDLE_TIMEOUT_SECONDS = 1_800;
    private static final int MIN_INFLIGHT_IDLE_TIMEOUT_SECONDS = 30;
    private static final int MAX_INFLIGHT_IDLE_TIMEOUT_SECONDS = 86_400;
    private static final int MAX_STALE_SWEEP_INTERVAL_SECONDS = 30;
    private static final long DEFAULT_DELETION_CANCEL_WAIT_MILLIS = 5_000L;
    private static final long MAX_DELETION_CANCEL_WAIT_MILLIS = 5_000L;
    public static final String SESSION_DELETION_CANCEL_WAIT_TIMED_OUT =
            "session_deletion_cancel_wait_timed_out";
    public static final String SESSION_DELETION_CANCEL_WAIT_INTERRUPTED =
            "session_deletion_cancel_wait_interrupted";

    /** Status of a chat run. */
    public enum Status { RUNNING, COMMITTING, CANCELLING, DONE, CANCELLED }

    /** Result of atomically starting a run or joining the current in-flight run. */
    public record BeginResult(ChatRunExecutionContext context, boolean owner, boolean retryableConflict) {
        public BeginResult(ChatRunExecutionContext context, boolean owner) {
            this(context, owner, false);
        }
    }

    /** Fixed, redacted failure when a session deletion fence cannot complete safely. */
    public static final class SessionDeletionFenceException extends RuntimeException {
        private final String reason;

        private SessionDeletionFenceException(String reason, Throwable cause) {
            super(reason, cause);
            this.reason = reason;
        }

        public static SessionDeletionFenceException waitTimedOut() {
            return new SessionDeletionFenceException(
                    SESSION_DELETION_CANCEL_WAIT_TIMED_OUT,
                    null);
        }

        private static SessionDeletionFenceException waitInterrupted(
                InterruptedException interrupted) {
            return new SessionDeletionFenceException(
                    SESSION_DELETION_CANCEL_WAIT_INTERRUPTED,
                    interrupted);
        }

        public String reason() {
            return reason;
        }
    }

    public record ExecutionLedgerSnapshot(List<Map<String, Object>> events, int totalCount) {
        public ExecutionLedgerSnapshot {
            events = events == null ? List.of() : List.copyOf(events);
            totalCount = Math.max(events.size(), totalCount);
        }
    }

    /** Redacted state projection for an already authorized exact-run request. */
    public record RunOutcomeView(
            String runIdentityHash,
            String generationOutcome,
            boolean generationSucceeded,
            boolean commitAttempted,
            boolean commitAccepted,
            boolean commitRejected,
            boolean persisted,
            int persistenceCount,
            String finalEmitResult,
            boolean finalDeliveryAccepted,
            String finalDeliveryFailureReason,
            int duplicateSuppressed,
            String terminalReason,
            int terminalEventCount,
            long elapsedMs,
            long firstAvailableSeq,
            long lastEventSeq,
            long terminalSeq,
            List<Map<String, Object>> executionEvents,
            String terminalCategory,
            String terminalCause,
            int totalExecutionEventCount,
            int omittedExecutionEventCount) {
        public RunOutcomeView(
                String runIdentityHash,
                String generationOutcome,
                boolean generationSucceeded,
                boolean commitAttempted,
                boolean commitAccepted,
                boolean commitRejected,
                boolean persisted,
                int persistenceCount,
                String finalEmitResult,
                boolean finalDeliveryAccepted,
                String finalDeliveryFailureReason,
                int duplicateSuppressed,
                String terminalReason,
                int terminalEventCount,
                long elapsedMs) {
            this(runIdentityHash, generationOutcome, generationSucceeded, commitAttempted, commitAccepted,
                    commitRejected, persisted, persistenceCount, finalEmitResult, finalDeliveryAccepted,
                    finalDeliveryFailureReason, duplicateSuppressed, terminalReason, terminalEventCount,
                    elapsedMs, 0L, 0L, 0L, List.of(), "NONE", null, 0, 0);
        }
        public RunOutcomeView(
                String runIdentityHash,
                String generationOutcome,
                boolean generationSucceeded,
                boolean commitAttempted,
                boolean commitAccepted,
                boolean commitRejected,
                boolean persisted,
                int persistenceCount,
                String finalEmitResult,
                boolean finalDeliveryAccepted,
                String finalDeliveryFailureReason,
                int duplicateSuppressed,
                String terminalReason,
                int terminalEventCount,
                long elapsedMs,
                long firstAvailableSeq,
                long lastEventSeq,
                long terminalSeq,
                List<Map<String, Object>> executionEvents) {
            this(runIdentityHash, generationOutcome, generationSucceeded, commitAttempted, commitAccepted,
                    commitRejected, persisted, persistenceCount, finalEmitResult, finalDeliveryAccepted,
                    finalDeliveryFailureReason, duplicateSuppressed, terminalReason, terminalEventCount,
                    elapsedMs, firstAvailableSeq, lastEventSeq, terminalSeq, executionEvents,
                    "NONE", null, executionEvents == null ? 0 : executionEvents.size(), 0);
        }
        public RunOutcomeView {
            executionEvents = executionEvents == null ? List.of() : List.copyOf(executionEvents);
            terminalCategory = terminalCategory == null || terminalCategory.isBlank() ? "NONE" : terminalCategory;
            totalExecutionEventCount = Math.max(0, totalExecutionEventCount);
            omittedExecutionEventCount = Math.max(0, omittedExecutionEventCount);
        }
    }

    public record PersistedAnswerReceipt(Long userMessageId, Long messageId,
            java.util.List<ChatStreamEvent.PlanStageSnapshot> planStages) {
        public PersistedAnswerReceipt(Long messageId, java.util.List<ChatStreamEvent.PlanStageSnapshot> planStages) {
            this(null, messageId, planStages);
        }

        public PersistedAnswerReceipt {
            planStages = planStages == null ? java.util.List.of() : java.util.List.copyOf(planStages);
        }
    }

    public record RunView(Status status, boolean current, RunOutcomeView outcome, PersistedAnswerReceipt answerReceipt) {
        public boolean terminal() {
            return status == Status.DONE || status == Status.CANCELLED;
        }
    }

    private record DetachedGuard(long detachedAtEpochMs) { }

    /** Holder for per-session run state. */
    static final class Run {
        final Long sessionId;
        final String runId = UUID.randomUUID().toString();
        volatile long ownerLeaseDeadlineNanos = Long.MAX_VALUE;
        volatile boolean ownerLeaseConfirmed = true;
        volatile boolean clusterFinalized;
        volatile boolean workerStopped;
        boolean durableDrainUnknown;
        final CompletableFuture<Void> workerExited = new CompletableFuture<>();
        final CompletableFuture<Void> effectsDrained = new CompletableFuture<>();
        ChatRunOwnerDirectory.TerminationEvidence clusterTermination;
        WorkerLifecycle workerLifecycle;
        String verifiedOwnerHash;
        String requestReceiptKeyHash;
        com.example.lms.service.web.WebResultCache.Scope priorEvidenceScope;
        com.example.lms.service.web.WebResultCache.Scope finalEvidenceScope;
        Long priorEvidenceUserMessageId;
        Long finalEvidenceUserMessageId;
        List<dev.langchain4j.rag.content.Content> finalWebEvidence = List.of();
        List<dev.langchain4j.rag.content.Content> priorWebEvidence = List.of();
        long priorEvidenceExpiresAtMillis;
        long finalEvidenceExpiresAtMillis;
        final Object gate = new Object();
        final ReentrantLock terminalWriteLock = new ReentrantLock();
        volatile boolean terminalWriteInProgress;
        boolean cancellationCallbacksComplete;
        List<ServerSentEvent<ChatStreamEvent>> cancellationTerminalEvidence = List.of();
        final Object commitLease = new Object();
        final AtomicBoolean codexSearchClaimed = new AtomicBoolean();
        final com.abandonware.ai.addons.budget.TimeBudget totalExecutionDeadline;
        final Object routingState = new Object();
        volatile com.example.lms.routing.RunRoutingSnapshot routingSnapshot;
        volatile com.example.lms.api.SettingsPlanProjection.View routingPlan;
        final Map<com.example.lms.routing.RoutingProfile.Role,com.example.lms.routing.RoutingInvocation> routingInvocations = new java.util.EnumMap<>(com.example.lms.routing.RoutingProfile.Role.class);
        String contextPreparationTaskId;
        String contextPreparationVersion;
        boolean contextPreparationAdopted;
        Long persistedUserMessageId;
        com.example.lms.service.understanding.UnderstandingCommitService.Intent understandingIntent;
        final Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink;
        volatile Status status = Status.RUNNING;
        long lastProgressMillis;
        boolean idleDiagnosticRecorded;
        Sinks.Many<ServerSentEvent<ChatStreamEvent>> producerSink;
        Disposable cancellationHandle;
        boolean terminalEvictionScheduled;
        volatile boolean deletionFence;
        boolean transcriptCommitClaimed;
        boolean clientAcknowledged;
        int interactiveSubscribers;
        DetachedGuard detachedGuard;
        ScheduledFuture<?> detachedGuardTask;
        final long outcomeStartedNanos = System.nanoTime();
        String generationOutcome = "pending";
        boolean generationSucceeded;
        boolean commitAttempted;
        boolean commitAccepted;
        boolean commitRejected;
        boolean persisted;
        PersistedAnswerReceipt answerReceipt;
        int persistenceCount;
        boolean terminalEventClaimed;
        String finalEmitResult = "not_attempted";
        boolean finalDeliveryAccepted;
        boolean syncResponseHandoffAccepted;
        String finalDeliveryFailureReason = "not_observed";
        int duplicateSuppressed;
        String terminalReason = "pending";
        int terminalEventCount;
        final CountDownLatch clientAcknowledgement = new CountDownLatch(1);
        final CountDownLatch cancellationComplete = new CountDownLatch(1);
        long cancellationAcceptedAtEpochMs;
        final Map<String, java.util.function.LongConsumer> cancellationObservers = new java.util.LinkedHashMap<>();
        long nextFrameSeq;
        long firstAvailableSeq;
        long lastEventSeq;
        long lastEvictedSeq;
        long terminalSeq;
        int totalExecutionEventCount;
        ServerSentEvent<ChatStreamEvent> openingSessionFrame;
        String terminalCategory = "NONE";
        String terminalCause;
        boolean detachedGuardTriggered;
        final java.util.HashSet<Long> pendingStampedSeqs = new java.util.HashSet<>();
        final java.util.LinkedHashSet<Long> finalizedStampedSeqs = new java.util.LinkedHashSet<>();
        final java.util.ArrayDeque<ServerSentEvent<ChatStreamEvent>> retainedFrames = new java.util.ArrayDeque<>();
        final java.util.ArrayList<ChatStreamEvent.ExecutionEventSignal> executionEvents = new java.util.ArrayList<>();

        Run(Long sessionId, Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink, long startedMillis) {
            this(sessionId, sink, startedMillis, null);
        }

        Run(Long sessionId, Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink, long startedMillis,
                com.abandonware.ai.addons.budget.TimeBudget totalExecutionDeadline) {
            this.totalExecutionDeadline = totalExecutionDeadline;
            this.sessionId = sessionId;
            this.sink = sink;
            this.lastProgressMillis = startedMillis;
        }
    }

    /** Current-run pointer per session. Terminal runs remain token-addressable until TTL. */
    private final Map<Long, Run> runs = new ConcurrentHashMap<>();
    private final Map<String, Run> runsByToken = new ConcurrentHashMap<>();

    private final ScheduledExecutorService evictor;
    private final LongSupplier clock;
    private final boolean ownsEvictor;
    private final AtomicBoolean staleSweepStarted = new AtomicBoolean();
    private volatile ScheduledFuture<?> staleSweep;
    private volatile ScheduledFuture<?> ownerSweep;
    private ChatRunCluster cluster;
    private ChatRunOwnerDirectory ownerDirectory;
    private com.example.lms.routing.RoutingProfileResolver routingProfileResolver;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    public void setRoutingProfileResolver(com.example.lms.routing.RoutingProfileResolver resolver) {
        this.routingProfileResolver = resolver;
    }

    private com.example.lms.routing.RunRoutingSnapshot captureRouting(Run run) {
        synchronized (run.routingState) {
            if (run.routingSnapshot == null) {
                try {
                    run.routingSnapshot = routingProfileResolver == null
                            ? com.example.lms.routing.RunRoutingSnapshot.disabled() : routingProfileResolver.capture();
                } catch (com.example.lms.routing.RoutingProfileResolver.Unavailable unavailable) {
                    run.routingSnapshot = com.example.lms.routing.RunRoutingSnapshot.unavailable();
                }
            }
            return run.routingSnapshot;
        }
    }

    com.example.lms.routing.RunRoutingSnapshot routingSnapshot(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) throw new com.example.lms.routing.RoutingProfileResolver.Unavailable();
        return captureRouting(run);
    }

    Optional<com.example.lms.routing.RoutingInvocation> routingInvocation(ChatRunExecutionContext context,com.example.lms.routing.RoutingProfile.Role role) {
        Run run=exactRun(context);
        if(run==null)throw new com.example.lms.routing.RoutingProfileResolver.Unavailable();
        synchronized(run.routingState){
            return captureRouting(run).binding(role).map(binding->run.routingInvocations.computeIfAbsent(role,
                    ignored->new com.example.lms.routing.RoutingInvocation(binding)));
        }
    }

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    public void setCluster(ChatRunCluster cluster) {
        this.cluster = cluster;
        this.ownerDirectory = cluster == null ? null : cluster.directory();
    }

    /** Local monotonic deadline is conservative relative to the DB lease. */
    private boolean leaseValid(Run run) {
        return !run.workerStopped && (ownerDirectory == null
                || (run.ownerLeaseConfirmed && System.nanoTime() < run.ownerLeaseDeadlineNanos));
    }

    void renewOwnerLeases() {
        if (ownerDirectory == null) return;
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(ChatRunOwnerDirectory.LEASE_MILLIS);
        var active = runsByToken.values().stream()
                .filter(r -> isInFlight(r.status) || r.terminalWriteInProgress
                        || (r.clusterTermination != null && !r.workerStopped)).toList();
        java.util.Set<String> renewed;
        try {
            renewed = ownerDirectory.renew(active.stream().map(r -> r.runId).collect(java.util.stream.Collectors.toSet()));
        } catch (RuntimeException unavailable) {
            active.forEach(run -> run.ownerLeaseConfirmed = false);
            log.warn("[AWX][chat-run] owner renewal unavailable; ownership=unknown action=retain_run_and_fence_authority");
            return;
        }
        for (Run run : active) {
            if (renewed.contains(run.runId)) {
                run.ownerLeaseDeadlineNanos = deadline;
                run.ownerLeaseConfirmed = true;
            } else {
                run.ownerLeaseConfirmed = false;
                // Missing renewal or elapsed lease is not proof that the worker died.
                // Retain the run; leaseValid still fences new calls and durable effects.
                try {
                    if (ownerDirectory.currentToken(run.sessionId)
                            .filter(token -> !token.equals(run.runId)).isPresent()) {
                        cancelRun(run, () -> { }, false, true);
                    }
                } catch (RuntimeException unavailable) {
                    log.warn("[AWX][chat-run] owner lookup unavailable; ownership=unknown action=retain_run_and_fence_authority");
                }
            }
        }
        for (Run run : runsByToken.values()) {
            if (isTerminal(run.status) && !run.clusterFinalized) scheduleTerminalEvictionOnce(run);
        }
        try { ownerDirectory.prune(); } catch (RuntimeException unavailable) { /* Retry on next bounded sweep. */ System.getLogger(ChatRunRegistry.class.getName()).log(System.Logger.Level.DEBUG,"owner directory prune failed; retried on next bounded sweep",unavailable);}
    }

    private void finishClusterOwner(Run run) {
        if (ownerDirectory == null || run.clusterFinalized || run.clusterTermination == null
                || !run.workerExited.isDone() || !run.effectsDrained.isDone()) return;
        try {
            boolean finalized = ownerDirectory.finish(run.sessionId, run.runId, ttlSeconds)
                    || ownerDirectory.recoverAfterTermination(run.clusterTermination, ttlSeconds);
            // Concurrent sweeps must never overwrite a successful finalization with false.
            if (finalized) run.clusterFinalized = true;
        }
        catch (RuntimeException unavailable) {
            log.warn("[AWX][chat-run] owner release unavailable; no automatic takeover");
        }
    }

    /** Capacity of the replay buffer when replaying past events on reattach. */
    @Value("${chat.resume.replay-capacity:512}")
    int replayCapacity = 512;

    /** Time-to-live for completed or cancelled runs (in seconds). */
    @Value("${chat.resume.ttl-seconds:300}")
    int ttlSeconds = 300;

    /** Compatibility key: diagnostic idle age, never a nonterminal run deadline. */
    @Value("${chat.resume.inflight-idle-timeout-seconds:1800}")
    int inflightIdleTimeoutSeconds = DEFAULT_INFLIGHT_IDLE_TIMEOUT_SECONDS;

    /** Maximum wait for an already-running exact cancellation before delete retries. */
    @Value("${chat.resume.deletion-cancel-wait-millis:5000}")
    long deletionCancelWaitMillis = DEFAULT_DELETION_CANCEL_WAIT_MILLIS;

    /** Opt-in total from run admission, not an ingress or per-call timeout. Zero preserves long answers. */
    @Value("${chat.run.total-timeout-millis:0}")
    long acceptedRunTotalTimeoutMillis;

    @Value("${chat.resume.detached-guard-millis:10000}")
    long detachedGuardMillis = 10_000L;

    public ChatRunRegistry() {
        this(Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "chat-run-evictor");
            t.setDaemon(true);
            return t;
        }), System::currentTimeMillis, true);
    }

    ChatRunRegistry(ScheduledExecutorService evictor) {
        this(evictor, System::currentTimeMillis, false);
    }

    ChatRunRegistry(ScheduledExecutorService evictor, LongSupplier clock, boolean ownsEvictor) {
        this(evictor, clock, ownsEvictor, null);
    }

    /** Isolated-store constructor; production still receives its directory through setCluster. */
    ChatRunRegistry(ScheduledExecutorService evictor, LongSupplier clock, boolean ownsEvictor,
                    ChatRunOwnerDirectory ownerDirectory) {
        this.evictor = Objects.requireNonNull(evictor, "evictor");
        this.clock = Objects.requireNonNull(clock, "clock");
        this.ownsEvictor = ownsEvictor;
        this.ownerDirectory = ownerDirectory;
    }

    @PostConstruct
    void startStaleSweep() {
        if (!staleSweepStarted.compareAndSet(false, true)) {
            return;
        }
        if (ownerDirectory != null) ownerSweep = evictor.scheduleWithFixedDelay(this::renewOwnerLeases, 2, 2, TimeUnit.SECONDS);
        long intervalSeconds = staleSweepIntervalSeconds();
        staleSweep = evictor.scheduleWithFixedDelay(
                this::runStaleSweepSafely,
                intervalSeconds,
                intervalSeconds,
                TimeUnit.SECONDS);
    }

    @PreDestroy
    void shutdown() {
        if (ownerSweep != null) ownerSweep.cancel(true);
        ScheduledFuture<?> sweep = staleSweep;
        if (sweep != null) {
            sweep.cancel(true);
        }
        if (ownsEvictor) {
            evictor.shutdownNow();
        }
    }

    private void runStaleSweepSafely() {
        try {
            runStaleSweepNow();
        } catch (Throwable failure) {
            log.warn("[AWX][chat-run] stale sweep failed stage=nonterminal-expiry type={}",
                    failure.getClass().getSimpleName());
        }
    }

    private int normalizedInflightIdleTimeoutSeconds() {
        int configured = inflightIdleTimeoutSeconds > 0
                ? inflightIdleTimeoutSeconds
                : DEFAULT_INFLIGHT_IDLE_TIMEOUT_SECONDS;
        return Math.max(
                MIN_INFLIGHT_IDLE_TIMEOUT_SECONDS,
                Math.min(MAX_INFLIGHT_IDLE_TIMEOUT_SECONDS, configured));
    }

    private long staleSweepIntervalSeconds() {
        return Math.max(
                1L,
                Math.min(
                        MAX_STALE_SWEEP_INTERVAL_SECONDS,
                        normalizedInflightIdleTimeoutSeconds() / 2L));
    }

    void runStaleSweepNow() {
        long nowMillis = clock.getAsLong();
        long idleTimeoutMillis = TimeUnit.SECONDS.toMillis(normalizedInflightIdleTimeoutSeconds());
        for (Run candidate : runs.values()) {
            timeoutIfStale(candidate, nowMillis, idleTimeoutMillis);
        }
    }

    private void timeoutIfStale(Run expectedRun, long nowMillis, long idleTimeoutMillis) {
        if (expectedRun == null) return;
        synchronized (expectedRun.gate) {
            if (runs.get(expectedRun.sessionId) != expectedRun
                    || runsByToken.get(expectedRun.runId) != expectedRun
                    || isTerminal(expectedRun.status)
                    || expectedRun.idleDiagnosticRecorded
                    || idleAgeMillis(nowMillis, expectedRun.lastProgressMillis) < idleTimeoutMillis) return;
            expectedRun.idleDiagnosticRecorded = true;
            log.info("[AWX] timeoutSource=ChatRunRegistry.idleDiagnostic phase=run_liveness runHash={} action=retain_run workerExit=not_observed",
                    SafeRedactor.hashValue(expectedRun.runId));
        }
    }

    /**
     * Atomically start a run or return the exact current run. Only the caller that
     * installs a new run is its execution owner.
     */
    public BeginResult beginOrJoin(Long sessionId) {
        if (sessionId == null) {
            throw new IllegalArgumentException("sessionId is required");
        }
        AtomicBoolean owner = new AtomicBoolean(false);
        AtomicBoolean retryableConflict = new AtomicBoolean(false);
        Run run = runs.compute(sessionId, (id, existing) -> {
            if (existing == null || (isTerminal(existing.status) && !existing.deletionFence
                    && !hasRunningWorker(existing))) {
                Run created = new Run(id, Sinks.many().replay().limit(replayCapacity), clock.getAsLong(), newAcceptedRunBudget());
                created.workerLifecycle = new WorkerLifecycle(created);
                if (existing != null) {
                    synchronized (existing.gate) {
                        if (existing.status == Status.DONE && !existing.deletionFence
                                && existing.generationSucceeded && existing.persisted
                                && hasAcceptedEvidenceDelivery(existing)
                                && !existing.finalWebEvidence.isEmpty()
                                && clock.getAsLong() < existing.finalEvidenceExpiresAtMillis) {
                            created.priorWebEvidence = existing.finalWebEvidence;
                            created.priorEvidenceScope = existing.finalEvidenceScope;
                            created.priorEvidenceUserMessageId = existing.finalEvidenceUserMessageId;
                            created.priorEvidenceExpiresAtMillis = existing.finalEvidenceExpiresAtMillis;
                        }
                    }
                }
                if (ownerDirectory != null) {
                    created.ownerLeaseDeadlineNanos = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(ChatRunOwnerDirectory.LEASE_MILLIS);
                    ownerDirectory.claim(id, created.runId);
                    created.clusterTermination = ownerDirectory.trackTermination(id, created.runId,
                            created.workerExited, created.effectsDrained).orElseThrow(ChatRunOwnerDirectory::unavailable);
                }
                owner.set(true);
                runsByToken.put(created.runId, created);
                return created;
            }
            retryableConflict.set(!existing.deletionFence);
            return existing;
        });
        captureRouting(run); // Outside the commit/cancellation gate and map mutation.
        return new BeginResult(contextFor(run, owner.get()), owner.get(), retryableConflict.get());
    }

    private static boolean hasAcceptedEvidenceDelivery(Run run) {
        return (run.finalDeliveryAccepted && "delivered".equals(run.terminalReason)
                && "ok".equals(run.finalEmitResult) && run.terminalEventCount == 1)
                || (run.syncResponseHandoffAccepted && "completed".equals(run.terminalReason));
    }

    /** Opaque exact-run handle. Controller owners must wire the actual worker boundary before integration. */
    public WorkerLifecycle workerLifecycle(ChatRunExecutionContext ownerContext) {
        Run run = exactRun(ownerContext);
        if (!isOwner(run, ownerContext) || run.workerLifecycle == null)
            throw new IllegalArgumentException("run_worker_owner_required");
        return run.workerLifecycle;
    }

    public final class WorkerLifecycle {
        private final Run run;
        private int state; // 0 NEW, 1 ENTERED, 2 EXITED, 3 NEVER_STARTED
        private Thread workerThread;
        private WorkerLifecycle(Run run) { this.run = run; }

        /** Called by the actual worker immediately before this run's body. False forbids body entry. */
        public boolean enter() {
            synchronized (run.gate) {
                if (state != 0) return false;
                if (isInFlight(run.status)) {
                    state = 1;
                    workerThread = Thread.currentThread();
                    return true;
                }
            }
            cancelBeforeStart();
            return false;
        }

        private boolean isRunning() {
            synchronized (run.gate) {
                return state == 1;
            }
        }

        /** Called only in the entered worker's outermost finally, after actual run-owned work returns. */
        public boolean exited() {
            synchronized (run.gate) {
                if (workerThread != Thread.currentThread() || (state != 1 && state != 2)) return false;
                state = 2;
                run.workerStopped = true;
            }
            run.workerExited.complete(null);
            completeWorkerDrain(run);
            return true;
        }

        /** Atomic zero-work proof. A racing/late worker must honor enter()==false and skip the body. */
        public boolean cancelBeforeStart() {
            synchronized (run.gate) {
                if (state != 0 && state != 3) return false;
                state = 3;
                run.workerStopped = true;
            }
            run.workerExited.complete(null);
            completeWorkerDrain(run);
            return true;
        }
    }

    private void completeWorkerDrain(Run run) {
        if (!run.workerStopped) return;
        // markDone does not create a worker receipt. Here the independent body/zero-work receipt already exists.
        boolean finalizePending;
        synchronized (run.gate) {
            finalizePending = isInFlight(run.status) && !run.terminalWriteInProgress;
        }
        if (finalizePending) {
            markDone(contextFor(run, true));
        }
        synchronized (run.gate) {
            if (run.terminalWriteInProgress || run.durableDrainUnknown || !isTerminal(run.status)) return;
            // workerStopped fences new admissions; an already-admitted synchronous action has returned.
            run.effectsDrained.complete(null);
        }
        scheduleTerminalEvictionOnce(run);
    }

    private static boolean validOwnerHash(String hash) {
        return hash != null && hash.matches("[a-f0-9]{64}");
    }

    /** Bind only the execution owner; this receipt never identifies another run by session alone. */
    public boolean bindRequestReceipt(ChatRunExecutionContext context, String ownerHash, String keyHash) {
        Run run = exactRun(context);
        if (!isOwner(run, context) || !validOwnerHash(ownerHash) || !validOwnerHash(keyHash)) return false;
        synchronized (run.gate) {
            if (runs.get(run.sessionId) != run || !isInFlight(run.status) || run.deletionFence || !leaseValid(run)
                    || (run.verifiedOwnerHash != null && !ownerHash.equals(run.verifiedOwnerHash))) return false;
            if (run.requestReceiptKeyHash != null) return keyHash.equals(run.requestReceiptKeyHash);
            run.verifiedOwnerHash = ownerHash;
            run.requestReceiptKeyHash = keyHash;
            return true;
        }
    }

    /** A miss (including eviction/restart/another node) is unknown, never a terminal receipt. */
    public Optional<String> tokenForRequestReceipt(Long sessionId, String ownerHash, String keyHash) {
        return sessionId == null ? Optional.empty()
                : uniqueRequestReceipt(sessionId, ownerHash, keyHash).map(run -> run.runId);
    }

    /** A first POST can lose its session frame. Resolve only a unique, owner-bound request. */
    public record RequestReceipt(Long sessionId, String runToken) {}

    public Optional<RequestReceipt> firstTurnReceipt(String ownerHash, String keyHash) {
        return uniqueRequestReceipt(null, ownerHash, keyHash).map(run -> new RequestReceipt(run.sessionId, run.runId));
    }

    private Optional<Run> uniqueRequestReceipt(Long sessionId, String ownerHash, String keyHash) {
        if (!validOwnerHash(ownerHash) || !validOwnerHash(keyHash)) return Optional.empty();
        Run found = null;
        for (Run run : runsByToken.values()) {
            synchronized (run.gate) {
                if ((sessionId != null && !sessionId.equals(run.sessionId)) || !ownerHash.equals(run.verifiedOwnerHash)
                        || !keyHash.equals(run.requestReceiptKeyHash)) continue;
                if (found != null) return Optional.empty(); // Ambiguous receipts fail closed.
                found = run;
            }
        }
        return Optional.ofNullable(found);
    }

    /** Private process-local carry; only the new exact execution owner can read it. */
    public List<dev.langchain4j.rag.content.Content> priorWebEvidence(ChatRunExecutionContext context, String ownerHash) {
        return priorWebEvidenceSnapshot(context, ownerHash).documents();
    }

    public record PriorWebEvidence(List<dev.langchain4j.rag.content.Content> documents, Long originUserMessageId) {
        public static final PriorWebEvidence EMPTY = new PriorWebEvidence(List.of(), null);
    }

    PriorWebEvidence priorWebEvidenceSnapshot(ChatRunExecutionContext context, String ownerHash) {
        return context == null || !validOwnerHash(ownerHash) ? PriorWebEvidence.EMPTY
                : priorWebEvidenceSnapshot(context,
                        com.example.lms.service.web.WebResultCache.Scope.publicWeb(ownerHash, context.sessionId()), false);
    }

    public PriorWebEvidence priorWebEvidenceSnapshot(ChatRunExecutionContext context,
            com.example.lms.service.web.WebResultCache.Scope scope, boolean requireFresh) {
        if (requireFresh || scope == null || context == null || !context.belongsToSession(scope.sessionId())) {
            return PriorWebEvidence.EMPTY;
        }
        String ownerHash = scope.ownerHash();
        Run run = exactRun(context);
        if (!isOwner(run, context)) return PriorWebEvidence.EMPTY;
        synchronized (run.gate) {
            if (runs.get(run.sessionId) != run || !isInFlight(run.status) || run.deletionFence || !leaseValid(run)
                    || !validOwnerHash(ownerHash)) return PriorWebEvidence.EMPTY;
            if (run.verifiedOwnerHash == null) run.verifiedOwnerHash = ownerHash;
            return ownerHash.equals(run.verifiedOwnerHash) && scope.equals(run.priorEvidenceScope)
                    && clock.getAsLong() < run.priorEvidenceExpiresAtMillis
                    ? new PriorWebEvidence(run.priorWebEvidence, run.priorEvidenceUserMessageId) : PriorWebEvidence.EMPTY;
        }
    }

    /** Stage final citable passages; they cannot be reused before normal final delivery. */
    public boolean stageWebEvidence(ChatRunExecutionContext context, String ownerHash,
            List<dev.langchain4j.rag.content.Content> documents, boolean reusedPriorEvidence) {
        return stageWebEvidence(context, ownerHash, documents, reusedPriorEvidence, false);
    }

    public boolean stageWebEvidence(ChatRunExecutionContext context, String ownerHash,
            List<dev.langchain4j.rag.content.Content> documents, boolean reusedPriorEvidence,
            boolean newlyVerifiedNormativeEvidence) {
        return context != null && validOwnerHash(ownerHash) && stageWebEvidence(context,
                com.example.lms.service.web.WebResultCache.Scope.publicWeb(ownerHash, context.sessionId()),
                documents, reusedPriorEvidence, newlyVerifiedNormativeEvidence);
    }

    public boolean stageWebEvidence(ChatRunExecutionContext context,
            com.example.lms.service.web.WebResultCache.Scope scope,
            List<dev.langchain4j.rag.content.Content> documents, boolean reusedPriorEvidence,
            boolean newlyVerifiedNormativeEvidence) {
        if (scope == null || context == null || !context.belongsToSession(scope.sessionId())) return false;
        String ownerHash = scope.ownerHash();
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        var bounded = new java.util.ArrayList<dev.langchain4j.rag.content.Content>();
        var priorRelationCopies = new java.util.IdentityHashMap<dev.langchain4j.rag.content.Content,
                dev.langchain4j.rag.content.Content>();
        int chars = 0;
        for (var doc : documents == null ? List.<dev.langchain4j.rag.content.Content>of() : documents) {
            if (doc == null || doc.textSegment() == null || bounded.size() == 8) continue;
            var original = doc.textSegment().metadata().toMap();
            String body = doc.textSegment().text();
            String url = doc.textSegment().metadata().getString("url");
            if (body == null || body.isBlank() || body.length() > 8000 || chars + body.length() > 48000
                    || com.example.lms.service.rag.RagEvidenceAttributionService.sanitizePublicUrl(url) == null
                    || !matchesEvidenceScope(original, scope)) continue;
            var metadata = new java.util.LinkedHashMap<String, Object>(Map.of("url", url, "kind", "WEB"));
            if (!copyCitationLines(original, metadata)) continue;
            if (!scope.equals(com.example.lms.service.web.WebResultCache.Scope.publicWeb(ownerHash, scope.sessionId()))) {
                metadata.put("graphScope", scope.graphScope());
                metadata.put("docVersion", scope.docVersion());
            }
            for (String key : List.of("title", "provider", "source")) {
                Object raw = doc.textSegment().metadata().toMap().get(key);
                if (raw instanceof String value && !value.isBlank() && value.length() <= 1_000) metadata.put(key, value);
            }
            for (String key : List.of("verifiedNormative", "verifiedOfficial")) {
                if ("true".equals(doc.textSegment().metadata().getString(key))) metadata.put(key, "true");
            }
            var copy = ChatRelationEvidenceStep.retainedRelationCopy(doc,
                    dev.langchain4j.data.segment.TextSegment.from(body,
                            dev.langchain4j.data.document.Metadata.from(metadata)));
            if (ChatRelationEvidenceStep.isRetainedRelationPassage(doc)) priorRelationCopies.put(copy, doc);
            bounded.add(copy);
            chars += body.length();
        }
        synchronized (run.gate) {
            if (runs.get(run.sessionId) != run || !isInFlight(run.status) || run.deletionFence || !leaseValid(run)
                    || !validOwnerHash(ownerHash) || !ownerHash.equals(run.verifiedOwnerHash)) return false;
            boolean priorValid = scope.equals(run.priorEvidenceScope)
                    && clock.getAsLong() < run.priorEvidenceExpiresAtMillis;
            bounded.removeIf(candidate -> {
                var original = priorRelationCopies.get(candidate);
                return original != null && (!priorValid || run.priorWebEvidence.stream().noneMatch(prior -> prior == original));
            });
            boolean newlyVerifiedSingleton = newlyVerifiedNormativeEvidence && !reusedPriorEvidence
                    && run.persistedUserMessageId != null && bounded.size() == 1
                    && "true".equals(bounded.get(0).textSegment().metadata().getString("verifiedNormative"));
            java.util.function.Predicate<dev.langchain4j.rag.content.Content> wasPrior =
                    candidate -> run.priorWebEvidence.stream()
                            .anyMatch(prior -> prior.textSegment().equals(candidate.textSegment()));
            if (reusedPriorEvidence) {
                if (!priorValid) bounded.clear();
                else bounded.removeIf(wasPrior.negate());
            } else if (!priorValid && !newlyVerifiedSingleton) {
                bounded.removeIf(wasPrior);
            }
            run.finalWebEvidence = List.copyOf(bounded);
            run.finalEvidenceScope = bounded.isEmpty() ? null : scope;
            boolean retainsPrior = priorValid && bounded.stream().anyMatch(wasPrior);
            run.finalEvidenceUserMessageId = null;
            boolean priorOfficialPair = reusedPriorEvidence && isVerifiedOfficialPair(run.priorWebEvidence);
            if (bounded.size() == 1 && !priorOfficialPair) {
                run.finalEvidenceUserMessageId = retainsPrior && !newlyVerifiedSingleton
                        ? run.priorEvidenceUserMessageId : run.persistedUserMessageId;
            } else if (isVerifiedOfficialPair(bounded)) {
                if (priorOfficialPair && priorValid) {
                    run.finalEvidenceUserMessageId = run.priorEvidenceUserMessageId;
                } else if (!reusedPriorEvidence && !retainsPrior) {
                    run.finalEvidenceUserMessageId = run.persistedUserMessageId;
                }
            }
            // A mixed set inherits the older deadline so a new search never renews an old passage.
            run.finalEvidenceExpiresAtMillis = retainsPrior ? run.priorEvidenceExpiresAtMillis : 0;
            return true;
        }
    }

    private static boolean copyCitationLines(Map<String, Object> original, Map<String, Object> copy) {
        Object startValue = original.get("lineStart");
        Object endValue = original.get("lineEnd");
        if (startValue == null && endValue == null) return true;
        if (startValue == null) return false;
        try {
            int start = Integer.parseInt(startValue.toString());
            Integer end = endValue == null ? null : Integer.valueOf(endValue.toString());
            if (start <= 0 || (end != null && end < start)) return false;
            copy.put("lineStart", start);
            if (end != null) copy.put("lineEnd", end);
            return true;
        } catch (NumberFormatException invalidRange) {
            return false;
        }
    }

    private static boolean matchesEvidenceScope(Map<String, Object> metadata,
            com.example.lms.service.web.WebResultCache.Scope scope) {
        return !"attachment".equals(metadata.get("source"))
                && !com.example.lms.service.rag.RagEvidenceAttributionService.isGraphEvidence(metadata)
                && matchesDeclaredPartition(metadata.get("ownerHash"), scope.ownerHash())
                && matchesDeclaredPartition(metadata.get("sessionId"), Long.toString(scope.sessionId()))
                && matchesDeclaredPartition(metadata.get("graphScope"), scope.graphScope())
                && matchesDeclaredPartition(metadata.get("docVersion"), scope.docVersion());
    }

    private static boolean matchesDeclaredPartition(Object declared, String verified) {
        return declared == null || verified.equals(String.valueOf(declared));
    }

    private static boolean isVerifiedOfficialPair(List<dev.langchain4j.rag.content.Content> documents) {
        return documents.stream().allMatch(document ->
                "true".equals(document.textSegment().metadata().getString("verifiedOfficial")))
                && documents.stream().map(com.example.lms.service.rag.RagEvidenceAttributionService::publicWebLocatorKey)
                        .filter(Objects::nonNull).distinct().count() == 2;
    }

    /** Attach to one current in-flight run using one map snapshot. */
    public Optional<Flux<ServerSentEvent<ChatStreamEvent>>> attachRunning(Long sessionId) {
        Run run = sessionId == null ? null : runs.get(sessionId);
        if (run == null || !isInFlight(run.status)) {
            return Optional.empty();
        }
        return Optional.of(run.sink.asFlux());
    }

    /** Attach to the exact token-addressed run, including a retained terminal replay. */
    public Optional<Flux<ServerSentEvent<ChatStreamEvent>>> attachExact(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        return run == null ? Optional.empty() : Optional.of(run.sink.asFlux());
    }

    /** Only HTTP consumers use this wrapper; internal replay bridges remain untracked. */
    public Optional<Flux<ServerSentEvent<ChatStreamEvent>>> attachInteractiveExact(Long sessionId, String runToken) {
        return attachInteractiveExact(sessionId, runToken, 0L);
    }

    /**
     * Attach to the exact token-addressed run with an optional contiguous frame cursor.
     * When {@code afterSeq <= 0}, full retained replay is preserved; when {@code afterSeq > 0},
     * the {@code session} capability frame is always preserved (so ready ACK disarms detachedGuard)
     * and subsequent frames are filtered to {@code seq > afterSeq}.
     */
    public Optional<Flux<ServerSentEvent<ChatStreamEvent>>> attachInteractiveExact(
            Long sessionId, String runToken, long afterSeq) {
        Run run = exactRun(sessionId, runToken);
        if (run == null && cluster != null) return cluster.attach(sessionId, runToken, afterSeq);
        return run == null ? Optional.empty() : Optional.of(Flux.defer(() -> {
            InteractiveClient client = interactiveClient();
            client.bind(contextFor(run, false));
            Flux<ServerSentEvent<ChatStreamEvent>> replay;
            synchronized (run.gate) {
                List<ServerSentEvent<ChatStreamEvent>> buffered = List.copyOf(run.retainedFrames);
                long snapshotLastSeq = run.lastEventSeq;
                long snapshotNextSeq = run.nextFrameSeq;
                long snapshotEvictedSeq = run.lastEvictedSeq;
                java.util.Set<Long> snapshotPendingSeqs = java.util.Set.copyOf(run.pendingStampedSeqs);
                ServerSentEvent<ChatStreamEvent> pinnedSession = run.openingSessionFrame;
                boolean sessionInBuffer = buffered.stream().anyMatch(ev -> ev != null && "session".equals(ev.event()));
                boolean sessionEvicted = pinnedSession != null && !sessionInBuffer;
                boolean sessionInInitial = sessionInBuffer || sessionEvicted;
                boolean cursorInWindow = afterSeq > 0L
                        && afterSeq >= Math.max(1L, snapshotEvictedSeq)
                        && afterSeq <= snapshotLastSeq;
                boolean cursorGap = afterSeq > 0L && !cursorInWindow && snapshotLastSeq > 0L;

                var initial = new java.util.ArrayList<ServerSentEvent<ChatStreamEvent>>(buffered.size() + 2);
                if (cursorInWindow) {
                    if (sessionEvicted) initial.add(pinnedSession);
                    for (ServerSentEvent<ChatStreamEvent> ev : buffered) {
                        if (ev != null && ("session".equals(ev.event()) || parseFrameSeq(ev.id()) > afterSeq)) {
                            initial.add(ev);
                        }
                    }
                } else if (cursorGap) {
                    initial.add(ServerSentEvent.<ChatStreamEvent>builder(
                                    ChatStreamEvent.status(new ChatStreamEvent.StatusSignal(
                                            "recovery",
                                            "resume_gap",
                                            "일부 이전 스트림 구간이 만료되어 유지 중인 구간부터 복구합니다",
                                            null, null, false)))
                            .event("status")
                            .build());
                    if (sessionEvicted) initial.add(pinnedSession);
                    initial.addAll(buffered);
                } else {
                    if (sessionEvicted) initial.add(pinnedSession);
                    initial.addAll(buffered);
                }
                var deliveredSnapshotSet = java.util.Collections.newSetFromMap(
                        new java.util.IdentityHashMap<ServerSentEvent<ChatStreamEvent>, Boolean>());
                deliveredSnapshotSet.addAll(buffered);
                Flux<ServerSentEvent<ChatStreamEvent>> liveTail = run.sink.asFlux()
                        .filter(ev -> {
                            if (ev == null || (sessionInInitial && "session".equals(ev.event()))) return false;
                            long s = parseFrameSeq(ev.id());
                            if (s > 0L) {
                                boolean emittedAfterSnapshot = s > snapshotNextSeq || snapshotPendingSeqs.contains(s);
                                if (!emittedAfterSnapshot) return false;
                                return !cursorInWindow || s > afterSeq;
                            }
                            return !deliveredSnapshotSet.contains(ev);
                        });
                replay = Flux.concat(Flux.fromIterable(List.copyOf(initial)), liveTail);
            }
            return interactiveSource(client, replay);
        }));
    }

    public InteractiveClient interactiveClient() { return new InteractiveClient(); }

    /** Comment writes allow the servlet transport to observe a closed idle socket. */
    public Flux<ServerSentEvent<ChatStreamEvent>> interactiveSource(
            InteractiveClient client, Flux<ServerSentEvent<ChatStreamEvent>> source) {
        return source.publish(shared -> Flux.merge(shared,
                Flux.interval(java.time.Duration.ofMillis(250))
                        .map(tick -> ServerSentEvent.<ChatStreamEvent>builder().comment("keepalive").build())
                        .takeUntilOther(shared.ignoreElements())))
                .doFinally(signal -> client.close(signal == reactor.core.publisher.SignalType.CANCEL
                        || signal == reactor.core.publisher.SignalType.ON_ERROR));
    }

    /** Handles disconnect both before and after asynchronous session creation. */
    public final class InteractiveClient {
        private Run attached;
        private boolean closed;
        private boolean disconnected;

        public void bind(ChatRunExecutionContext context) {
            Run next = exactRun(context), previous;
            boolean releaseImmediately, cancel;
            synchronized (this) {
                if (next == null || next == attached) return;
                previous = attached;
                attached = next;
                synchronized (next.gate) {
                    next.interactiveSubscribers++;
                    clearDetachedGuard(next);
                }
                releaseImmediately = closed;
                cancel = disconnected;
            }
            if (previous != null && !releaseImmediately) release(previous, false);
            if (releaseImmediately) release(next, cancel);
        }

        public void disconnect() { close(true); }

        private void close(boolean cancel) {
            Run run;
            synchronized (this) {
                if (closed) return;
                closed = true;
                disconnected = cancel;
                run = attached;
            }
            if (run != null) release(run, cancel);
        }

        private void release(Run run, boolean disconnected) {
            synchronized (run.gate) {
                run.interactiveSubscribers--;
                if (disconnected && run.interactiveSubscribers == 0 && run.status == Status.RUNNING
                        && !run.clientAcknowledged && !"ok".equals(run.finalEmitResult)) {
                    armDetachedGuard(run);
                }
            }
        }
    }

    // Call with run.gate held. The same guard identity must still be present at expiry.
    private void armDetachedGuard(Run run) {
        DetachedGuard guard = new DetachedGuard(clock.getAsLong());
        run.detachedGuard = guard;
        try {
            run.detachedGuardTask = evictor.schedule(() -> {
                cancelRun(run, () -> log.info("[LLM_SSE_DETACHED_GUARD] runHash={} detachedAtEpochMs={}",
                                SafeRedactor.hashValue(run.runId), guard.detachedAtEpochMs()),
                        true, false, List.of(), guard);
            }, Math.max(1L, detachedGuardMillis), TimeUnit.MILLISECONDS);
        } catch (java.util.concurrent.RejectedExecutionException shuttingDown) {
            clearDetachedGuard(run);
            log.debug("[LLM_SSE_DETACHED_GUARD] scheduler unavailable");
        }
    }

    private static void clearDetachedGuard(Run run) {
        run.detachedGuard = null;
        if (run.detachedGuardTask != null) {
            run.detachedGuardTask.cancel(false);
            run.detachedGuardTask = null;
        }
    }

    /** Attach to the exact run represented by the opaque context. */
    public Flux<ServerSentEvent<ChatStreamEvent>> attach(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return run == null ? Flux.empty() : run.sink.asFlux();
    }

    /** Emit into the replay buffer only while this exact run remains in flight. */
    public boolean emit(ChatRunExecutionContext context,
                        ServerSentEvent<ChatStreamEvent> event) {
        if (event == null) {
            return false;
        }
        Run run = exactRun(context);
        if (run == null) {
            return false;
        }
        synchronized (run.gate) {
            if (!isInFlight(run.status) || !leaseValid(run)) {
                return false;
            }
            if (event.comment() != null && event.data() == null && event.event() == null) {
                boolean emittedComment = run.sink.tryEmitNext(event).isSuccess();
                if (emittedComment) touchProgress(run);
                return emittedComment;
            }
            long existingSeq = parseFrameSeq(event.id());
            boolean preStamped = existingSeq > 0L;
            if (preStamped && run.finalizedStampedSeqs.contains(existingSeq)) {
                return false;
            }
            long prevNextSeq = run.nextFrameSeq;
            ServerSentEvent<ChatStreamEvent> stamped = prepareFrameForEmitUnderGate(run, event, existingSeq);
            if (stamped == null) {
                return false;
            }
            long stampedSeq = parseFrameSeq(stamped.id());
            if (preStamped) {
                run.pendingStampedSeqs.remove(existingSeq);
                recordFinalizedStampedSeqUnderGate(run, existingSeq);
            }
            boolean emitted = run.sink.tryEmitNext(stamped).isSuccess();
            if (emitted) {
                if (stampedSeq > 0L && stampedSeq != existingSeq) {
                    recordFinalizedStampedSeqUnderGate(run, stampedSeq);
                }
                commitEmittedFrameUnderGate(run, stamped, stampedSeq);
            } else if (!preStamped || stampedSeq != existingSeq) {
                run.nextFrameSeq = prevNextSeq;
            }
            return emitted;
        }
    }

    ServerSentEvent<ChatStreamEvent> stampStreamFrame(
            ChatRunExecutionContext context,
            ServerSentEvent<ChatStreamEvent> rawEvent,
            boolean allowCommitting) {
        if (rawEvent == null) return null;
        Run run = exactRun(context);
        if (!isOwner(run, context)) return null;
        synchronized (run.gate) {
            boolean allowed = run.status == Status.RUNNING || (allowCommitting && run.status == Status.COMMITTING);
            if (!allowed || run.deletionFence || !leaseValid(run)) {
                return null;
            }
            if (rawEvent.comment() != null && rawEvent.data() == null && rawEvent.event() == null) {
                return rawEvent;
            }
            long existingSeq = parseFrameSeq(rawEvent.id());
            if (existingSeq > 0L) {
                return rawEvent;
            }
            // Reserve only the frame ID and bind seq/task onto the immutable payload.
            // Do NOT advance lastEventSeq, firstAvailableSeq, terminalSeq, retainedFrames, or executionEvents
            // until emit(...) confirms sink acceptance (commit-on-emit).
            long seq = ++run.nextFrameSeq;
            if (run.pendingStampedSeqs.size() >= 1024 && run.lastEvictedSeq > 0L) {
                run.pendingStampedSeqs.removeIf(s -> s <= run.lastEvictedSeq);
            }
            run.pendingStampedSeqs.add(seq);
            return buildStampedEventUnderGate(run, rawEvent, seq);
        }
    }

    boolean recordExecutionEventOnly(
            ChatRunExecutionContext context,
            ChatStreamEvent.ExecutionEventSignal signal,
            boolean allowCommitting) {
        if (signal == null) return false;
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            boolean allowed = run.status == Status.RUNNING || (allowCommitting && run.status == Status.COMMITTING);
            if (!allowed || run.deletionFence || !leaseValid(run)) return false;
            // Trace-only observations emit no SSE frame; never advance nextFrameSeq/firstAvailableSeq.
            long traceSeq = run.lastEventSeq > 0L ? run.lastEventSeq : (run.totalExecutionEventCount + 1L);
            appendExecutionEventUnderGate(run, signal.withSeqAndTask(traceSeq, SafeRedactor.hashValue(run.runId)));
            touchProgress(run);
            return true;
        }
    }

    List<Map<String, Object>> executionEventsTrace(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) return List.of();
        synchronized (run.gate) {
            return executionEventsMapListUnderGate(run);
        }
    }

    int totalExecutionEventsCount(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) return 0;
        synchronized (run.gate) {
            return run.totalExecutionEventCount;
        }
    }

    public ExecutionLedgerSnapshot executionLedgerSnapshot(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) return new ExecutionLedgerSnapshot(List.of(), 0);
        synchronized (run.gate) {
            return new ExecutionLedgerSnapshot(executionEventsMapListUnderGate(run), run.totalExecutionEventCount);
        }
    }

    public int totalExecutionEventsCountPublic(ChatRunExecutionContext context) {
        return totalExecutionEventsCount(context);
    }

    String taskIdHash(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return run == null ? null : SafeRedactor.hashValue(run.runId);
    }

    private ServerSentEvent<ChatStreamEvent> prepareFrameForEmitUnderGate(
            Run run,
            ServerSentEvent<ChatStreamEvent> event,
            long existingSeq) {
        if (event == null) return null;
        if (existingSeq > 0L) {
            if (existingSeq <= run.lastEventSeq) {
                // Out-of-order pre-stamped arrival (e.g., N and N+1 reserved, N+1 emitted first):
                // promote N to a fresh monotonic sequence (> lastEventSeq) so neither initial buffered
                // replay nor liveTail nor client Last-Event-ID: N+1 can ever skip N.
                long promotedSeq = ++run.nextFrameSeq;
                return buildStampedEventUnderGate(run, event, promotedSeq);
            }
            if (existingSeq > run.nextFrameSeq) {
                run.nextFrameSeq = existingSeq;
            }
            ChatStreamEvent data = event.data();
            if (data != null && data.executionEvent() != null
                    && (data.executionEvent().seq() == null || data.executionEvent().seq() != existingSeq)) {
                return buildStampedEventUnderGate(run, event, existingSeq);
            }
            return event;
        }
        long seq = ++run.nextFrameSeq;
        return buildStampedEventUnderGate(run, event, seq);
    }

    private static ServerSentEvent<ChatStreamEvent> buildStampedEventUnderGate(
            Run run,
            ServerSentEvent<ChatStreamEvent> event,
            long seq) {
        ChatStreamEvent data = event.data();
        if (data != null && data.executionEvent() != null) {
            ChatStreamEvent.ExecutionEventSignal bound = data.executionEvent()
                    .withSeqAndTask(seq, SafeRedactor.hashValue(run.runId));
            data = data.withExecutionEvent(bound);
        }
        return ServerSentEvent.<ChatStreamEvent>builder(data)
                .id(Long.toString(seq))
                .event(event.event() != null ? event.event() : (data != null ? data.type() : null))
                .retry(event.retry())
                .comment(event.comment())
                .build();
    }

    private static void recordFinalizedStampedSeqUnderGate(Run run, long seq) {
        if (seq <= 0L) return;
        if (run.finalizedStampedSeqs.size() >= 2048) {
            var it = run.finalizedStampedSeqs.iterator();
            if (it.hasNext()) {
                it.next();
                it.remove();
            }
        }
        run.finalizedStampedSeqs.add(seq);
    }

    private void commitEmittedFrameUnderGate(
            Run run,
            ServerSentEvent<ChatStreamEvent> stamped,
            long seq) {
        if (seq > 0L && seq > run.lastEventSeq) {
            run.lastEventSeq = seq;
        }
        if (stamped.comment() == null || stamped.data() != null || stamped.event() != null) {
            int cap = Math.max(1, replayCapacity);
            while (run.retainedFrames.size() >= cap) {
                ServerSentEvent<ChatStreamEvent> evicted = run.retainedFrames.pollFirst();
                long evictedSeq = evicted == null ? 0L : parseFrameSeq(evicted.id());
                if (evictedSeq > run.lastEvictedSeq) {
                    run.lastEvictedSeq = evictedSeq;
                }
            }
            run.retainedFrames.addLast(stamped);
            long minRetainedSeq = Long.MAX_VALUE;
            for (ServerSentEvent<ChatStreamEvent> f : run.retainedFrames) {
                long fs = parseFrameSeq(f.id());
                if (fs > 0L && fs < minRetainedSeq) {
                    minRetainedSeq = fs;
                }
            }
            if (minRetainedSeq != Long.MAX_VALUE) {
                run.firstAvailableSeq = minRetainedSeq;
            } else if (seq > 0L && run.firstAvailableSeq == 0L) {
                run.firstAvailableSeq = seq;
            }
        }
        ChatStreamEvent data = stamped.data();
        if (data != null) {
            if (data.executionEvent() != null) {
                appendExecutionEventUnderGate(run, data.executionEvent());
            }
            if ("final".equals(data.type()) && seq > 0L) {
                run.terminalSeq = seq;
            }
            if ("session".equals(stamped.event()) || "session".equals(data.type())) {
                run.openingSessionFrame = stamped;
            }
            if (data.pipelineSnapshot() != null) {
                run.routingPlan = com.example.lms.api.SettingsPlanProjection.fromPipeline(data.pipelineSnapshot());
            }
        }
        touchProgress(run);
    }

    private static final java.util.Set<String> PINNED_MILESTONE_EVENTS = java.util.Set.of(
            "TASK_STARTED", "PLAN_UPDATED", "EVIDENCE_FOUND", "FILE_CHANGED",
            "SEARCH_STARTED", "SEARCH_COMPLETED", "TOOL_FAILED", "VALIDATION_COMPLETED", "TASK_COMPLETED", "TASK_CANCELLED");

    private static void appendExecutionEventUnderGate(Run run, ChatStreamEvent.ExecutionEventSignal signal) {
        if (signal == null) return;
        // Deduplicate pre-persistence and final TASK_COMPLETED into a single terminal event slot anywhere in ledger.
        if ("TASK_COMPLETED".equals(signal.eventType()) && !run.executionEvents.isEmpty()) {
            for (int i = run.executionEvents.size() - 1; i >= 0; i--) {
                if ("TASK_COMPLETED".equals(run.executionEvents.get(i).eventType())) {
                    run.executionEvents.set(i, signal);
                    return;
                }
            }
        }
        run.totalExecutionEventCount++;
        if (run.executionEvents.size() >= 64) {
            int evictIdx = -1;
            for (int i = 1; i < run.executionEvents.size(); i++) {
                if (!PINNED_MILESTONE_EVENTS.contains(run.executionEvents.get(i).eventType())) {
                    evictIdx = i;
                    break;
                }
            }
            run.executionEvents.remove(evictIdx > 0 ? evictIdx : 1);
        }
        run.executionEvents.add(signal);
    }

    private static List<Map<String, Object>> executionEventsMapListUnderGate(Run run) {
        if (run.executionEvents.isEmpty()) return List.of();
        var rows = new java.util.ArrayList<Map<String, Object>>(run.executionEvents.size());
        for (ChatStreamEvent.ExecutionEventSignal item : run.executionEvents) {
            rows.add(item.toTraceMap());
        }
        return List.copyOf(rows);
    }

    private static long parseFrameSeq(String rawId) {
        if (rawId == null || rawId.isBlank() || rawId.length() > 18) return 0L;
        for (int i = 0; i < rawId.length(); i++) {
            char c = rawId.charAt(i);
            if (c < '0' || c > '9') return 0L;
        }
        try {
            return Long.parseLong(rawId);
        } catch (NumberFormatException invalid) {
            return 0L;
        }
    }

    /** Exact cancellation used by the HTTP boundary. Stale tokens are rejected. */
    public boolean cancelExact(Long sessionId, String runToken) {
        return cancelExact(sessionId, runToken, () -> { });
    }

    /**
     * Exact cancellation with a terminal action. The run remains non-replaceable
     * in CANCELLING until the action finishes, preventing a delayed R1 terminal
     * record from being appended after R2 starts.
     */
    public boolean cancelExact(Long sessionId, String runToken, Runnable beforeTerminal) {
        if (exactRun(sessionId, runToken) == null && cluster != null) return cluster.control("cancel", sessionId, runToken);
        return cancelRun(exactRun(sessionId, runToken), beforeTerminal, false, false);
    }

    /** A receipt may expose the run before its question exists. Only append a marker to a bound turn. */
    public boolean hasQuestionForStoppedMarker(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        if (run == null) return false;
        synchronized (run.gate) {
            return run.status == Status.CANCELLING && !run.deletionFence && run.persistedUserMessageId != null;
        }
    }

    /**
     * Fence every execution identity for a session before its durable history is
     * deleted. Unlike ordinary exact-token Stop, this also cancels a run that has
     * entered COMMITTING and keeps the terminal session id non-replaceable until
     * the existing terminal TTL expires.
     */
    public void cancelSessionForDeletion(Long sessionId) {
        if (sessionId == null) {
            throw new IllegalArgumentException("sessionId is required");
        }
        long deadlineNanos = System.nanoTime()
                + TimeUnit.MILLISECONDS.toNanos(boundedDeletionCancelWaitMillis());
        if (cluster != null) cluster.fenceDeletion(sessionId);
        AtomicReference<Run> selected = new AtomicReference<>();
        runs.compute(sessionId, (id, existing) -> {
            Run run = existing;
            if (run == null || isTerminal(run.status)) {
                run = new Run(
                        id,
                        Sinks.many().replay().limit(Math.max(1, replayCapacity)),
                        clock.getAsLong());
                runsByToken.put(run.runId, run);
            }
            synchronized (run.gate) {
                run.deletionFence = true;
            }
            selected.set(run);
            return run;
        });

        Run run = selected.get();
        cancelRun(run, () -> { }, false, true);

        boolean cancellationInProgress;
        synchronized (run.gate) {
            cancellationInProgress = run.status == Status.CANCELLING;
            if (isTerminal(run.status)) {
                run.terminalReason = "session_deleted";
            }
        }
        if (cancellationInProgress) {
            try {
                long remaining = Math.max(0L, deadlineNanos - System.nanoTime());
                boolean completed = run.cancellationComplete.await(remaining, TimeUnit.NANOSECONDS);
                if (!completed) {
                    throw SessionDeletionFenceException.waitTimedOut();
                }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                throw SessionDeletionFenceException.waitInterrupted(interrupted);
            }
        }
        scheduleTerminalEvictionOnce(run);
    }

    private long boundedDeletionCancelWaitMillis() {
        return Math.max(1L, Math.min(MAX_DELETION_CANCEL_WAIT_MILLIS, deletionCancelWaitMillis));
    }

    /** Record that the exact client received its run capability. */
    public boolean acknowledgeExact(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        if (run == null && cluster != null) return cluster.control("ready", sessionId, runToken);
        if (run == null) {
            return false;
        }
        synchronized (run.gate) {
            if (!isInFlight(run.status)) {
                return false;
            }
            run.clientAcknowledged = true;
            run.clientAcknowledgement.countDown();
            touchProgress(run);
            return true;
        }
    }

    /** Record browser-visible final delivery for one retained exact run. */
    public boolean acknowledgeFinalDeliveryExact(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        if (run == null && cluster != null) return cluster.control("final", sessionId, runToken);
        if (run == null) {
            return false;
        }
        synchronized (run.gate) {
            if (!run.persisted || !"ok".equals(run.finalEmitResult) || run.terminalEventCount != 1) {
                return false;
            }
            if (run.finalDeliveryAccepted && "delivered".equals(run.terminalReason)) return true;
            run.finalDeliveryAccepted = true;
            run.finalDeliveryFailureReason = "none";
            run.terminalReason = "delivered";
            if (isInFlight(run.status)) {
                touchProgress(run);
            }
            return true;
        }
    }

    /** Record delivery restored from the persisted transcript after transport loss. */
    public boolean acknowledgeRecoveredDeliveryExact(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        if (run == null && cluster != null) return cluster.control("recovery", sessionId, runToken);
        if (run == null) return false;
        synchronized (run.gate) {
            // Recovery requires the same current, committed pair that exact state can expose.
            var pair = run.answerReceipt;
            if (!run.persisted || !run.terminalEventClaimed || pair == null
                    || pair.userMessageId() == null || pair.messageId() == null
                    || pair.userMessageId().equals(pair.messageId())
                    || currentRunToken(sessionId).filter(run.runId::equals).isEmpty()) return false;
            if (run.finalDeliveryAccepted) return true;
            run.finalDeliveryAccepted = true;
            run.finalDeliveryFailureReason = "none";
            run.terminalReason = "recovered";
            if (isInFlight(run.status)) {
                touchProgress(run);
            }
            return true;
        }
    }

    /** Record successful handoff of an eligible persisted synchronous response to MVC. */
    public boolean recordSyncResponseHandoff(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (runs.get(run.sessionId) != run || run.status != Status.COMMITTING
                    || run.deletionFence || run.terminalWriteInProgress || !leaseValid(run)
                    || !run.generationSucceeded || !run.commitAccepted || !run.persisted
                    || run.answerReceipt == null || run.answerReceipt.messageId() == null
                    || run.answerReceipt.messageId() <= 0 || run.finalWebEvidence.isEmpty()
                    || !"completed".equals(run.terminalReason) || run.terminalEventClaimed
                    || run.terminalEventCount != 0 || !"not_attempted".equals(run.finalEmitResult)) {
                return false;
            }
            run.syncResponseHandoffAccepted = true;
            return true;
        }
    }

    /** Cancel an owner run only when its capability was never acknowledged. */
    public boolean cancelIfUnacknowledged(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return isOwner(run, context) && cancelRun(run, () -> { }, true, false);
    }

    /**
     * Cancel an unacknowledged owner run and atomically append its already typed
     * terminal evidence before the exact replay sink is completed.
     */
    public boolean cancelIfUnacknowledged(
            ChatRunExecutionContext context,
            List<ServerSentEvent<ChatStreamEvent>> terminalEvidence) {
        List<ServerSentEvent<ChatStreamEvent>> evidence =
                List.copyOf(Objects.requireNonNull(terminalEvidence, "terminalEvidence"));
        Run run = exactRun(context);
        return isOwner(run, context)
                && cancelRun(run, () -> { }, true, false, evidence);
    }

    boolean awaitClientAcknowledgement(ChatRunExecutionContext context, long timeoutMillis) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) {
            return false;
        }
        try {
            run.clientAcknowledgement.await(Math.max(0L, timeoutMillis), TimeUnit.MILLISECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return false;
        }
        synchronized (run.gate) {
            return run.clientAcknowledged && isInFlight(run.status);
        }
    }

    /** Complete one exact run. A stale owner can never complete its replacement. */
    public boolean markDone(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) {
            return false;
        }
        synchronized (run.gate) {
            if (!isInFlight(run.status) || run.terminalWriteInProgress) {
                return false;
            }
            if (!run.finalWebEvidence.isEmpty() && run.finalEvidenceExpiresAtMillis == 0) {
                run.finalEvidenceExpiresAtMillis = clock.getAsLong() + Math.max(0L, ttlSeconds) * 1000L;
            }
            run.status = Status.DONE;
            clearDetachedGuard(run);
            run.clientAcknowledgement.countDown();
            run.sink.tryEmitComplete();
            run.cancellationHandle = null;
        }
        scheduleTerminalEvictionOnce(run);
        return true;
    }

    boolean tryBeginCommit(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) {
            return false;
        }
        synchronized (run.gate) {
            if (run.status != Status.RUNNING || !leaseValid(run)) {
                return false;
            }
            run.status = Status.COMMITTING;
            touchProgress(run);
            return true;
        }
    }

    /**
     * Claim the transcript persistence stage once. It may be the first durable
     * stage when workflow memory persistence was skipped, or follow that stage.
     */
    boolean tryBeginTranscriptCommit(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) {
            return false;
        }
        synchronized (run.gate) {
            run.commitAttempted = true;
            if (!isInFlight(run.status) || !leaseValid(run) || run.transcriptCommitClaimed) {
                run.commitRejected = true;
                return false;
            }
            run.status = Status.COMMITTING;
            run.transcriptCommitClaimed = true;
            run.commitAccepted = true;
            touchProgress(run);
            return true;
        }
    }

    boolean markGenerationSucceeded(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status)) return false;
            run.generationSucceeded = true;
            run.generationOutcome = "success";
            touchProgress(run);
            return true;
        }
    }

    boolean markPersisted(ChatRunExecutionContext context, PersistedAnswerReceipt answerReceipt) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!run.transcriptCommitClaimed || !isInFlight(run.status)) {
                return false;
            }
            if (run.persisted) {
                run.duplicateSuppressed++;
                return false;
            }
            run.persisted = true;
            // Snapshot both committed IDs under the same gate. Never infer the question from history order.
            run.answerReceipt = answerReceipt == null ? null : new PersistedAnswerReceipt(
                    run.persistedUserMessageId, answerReceipt.messageId(), answerReceipt.planStages());
            run.persistenceCount = 1;
            touchProgress(run);
            return true;
        }
    }

    boolean claimTerminalEvent(ChatRunExecutionContext context, String reason) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status) || run.terminalEventClaimed) {
                run.duplicateSuppressed++;
                return false;
            }
            run.terminalEventClaimed = true;
            run.terminalReason = boundedReason(reason, "terminal_pending");
            touchProgress(run);
            return true;
        }
    }

    boolean recordFinalEmit(
            ChatRunExecutionContext context,
            String emitResult,
            boolean clientDetached) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status)) return false;
            String normalized = boundedReason(emitResult, "unknown").toLowerCase(java.util.Locale.ROOT);
            run.finalEmitResult = normalized;
            if ("ok".equals(normalized)) {
                run.terminalEventCount = 1;
                if (!run.finalDeliveryAccepted) {
                    run.finalDeliveryFailureReason = clientDetached ? "client_detached" : "ack_pending";
                    run.terminalReason = clientDetached ? "delivery_pending_detached" : "delivery_pending";
                }
            } else {
                if (!run.finalDeliveryAccepted) {
                    run.finalDeliveryFailureReason = "final_emit_failed";
                    run.terminalReason = "delivery_failed";
                }
            }
            touchProgress(run);
            return true;
        }
    }

    public boolean recordClassifiedTerminal(
            ChatRunExecutionContext context,
            String reason,
            String category,
            String cause) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status) && run.status != Status.CANCELLING) return false;
            if ("pending".equals(run.generationOutcome)) {
                run.generationOutcome = "error".equals(reason) ? "failed" : boundedReason(reason, "unknown");
            }
            run.terminalReason = boundedReason(reason, "unknown");
            applyTerminalClassificationUnderGate(run, reason, category, cause);
            touchProgress(run);
            return true;
        }
    }

    private static void applyTerminalClassificationUnderGate(Run run, String reason, String explicitCategory, String explicitCause) {
        if (explicitCause != null && !explicitCause.isBlank()) {
            run.terminalCategory = explicitCategory != null && !explicitCategory.isBlank() ? explicitCategory : "RESULT";
            run.terminalCause = explicitCause;
            return;
        }
        if (run.terminalCause != null) return;
        String r = reason == null ? "" : reason.toLowerCase(java.util.Locale.ROOT);
        if (r.contains("unauthorized") || r.contains("auth_missing") || r.endsWith("_401") || "http_401".equals(r)) {
            run.terminalCategory = "PROVIDER";
            run.terminalCause = "PROVIDER_AUTH_401";
        } else if (r.contains("forbidden") || r.endsWith("_403") || "http_403".equals(r)) {
            run.terminalCategory = "PROVIDER";
            run.terminalCause = "PROVIDER_FORBIDDEN_403";
        } else if (r.contains("rate_limit") || r.contains("quota_exceeded") || r.endsWith("_429") || "http_429".equals(r)) {
            run.terminalCategory = "PROVIDER";
            run.terminalCause = "PROVIDER_RATE_LIMIT_429";
        } else if (r.contains("late_after_deadline")) {
            run.terminalCategory = "DEADLINE";
            run.terminalCause = "LATE_AFTER_DEADLINE";
        } else if (r.contains("deadline") || r.contains("timeout") || r.contains("wait_expired")) {
            run.terminalCategory = "DEADLINE";
            run.terminalCause = "LOCAL_WAIT_EXPIRED";
        } else if (r.contains("transport_disconnect") || r.contains("client_disconnected")) {
            run.terminalCategory = "TRANSPORT";
            run.terminalCause = "TRANSPORT_DISCONNECTED";
        } else if (r.contains("persistence_failed")) {
            run.terminalCategory = "RESULT";
            run.terminalCause = "PERSISTENCE_FAILED";
        } else if (r.contains("validation") || r.contains("evidence_held") || r.contains("body_invalid")) {
            run.terminalCategory = "RESULT";
            run.terminalCause = "VALIDATION_OR_EVIDENCE_HELD";
        } else if ("error".equals(r) || r.contains("failed")) {
            run.terminalCategory = "RESULT";
            run.terminalCause = "TASK_ERROR";
        }
    }

    boolean recordTerminalWithoutFinal(ChatRunExecutionContext context, String reason) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status)) return false;
            if ("pending".equals(run.generationOutcome)) {
                run.generationOutcome = "error".equals(reason) ? "failed" : boundedReason(reason, "unknown");
            }
            run.terminalReason = boundedReason(reason, "unknown");
            applyTerminalClassificationUnderGate(run, reason, null, null);
            touchProgress(run);
            return true;
        }
    }

    /**
     * Linearize one already-admitted durable terminal side effect with session
     * deletion. Writes are serialized independently of the control gate; deletion
     * fences new writes and waits for an admitted write to drain before finishing.
     */
    boolean runTerminalSideEffect(ChatRunExecutionContext context, Runnable action) {
        Run run = exactRun(context);
        if (!isOwner(run, context) || action == null) {
            return false;
        }
        synchronized (run.gate) {
            if (run.status != Status.COMMITTING || run.deletionFence || !leaseValid(run)) {
                return false;
            }
        }
        run.terminalWriteLock.lock();
        try {
            synchronized (run.gate) {
                if (exactRun(context) != run || runs.get(run.sessionId) != run
                        || run.status != Status.COMMITTING || run.deletionFence
                        || !leaseValid(run) || run.terminalWriteInProgress) return false;
                run.terminalWriteInProgress = true;
            }
            try {
                action.run();
                return true;
            } catch (RuntimeException | Error failure) {
                // A failed synchronous write can have an unknown durable outcome; return is not settlement proof.
                synchronized (run.gate) { run.durableDrainUnknown = true; }
                throw failure;
            } finally {
                synchronized (run.gate) {
                    run.terminalWriteInProgress = false;
                    touchProgress(run);
                }
            }
        } finally {
            run.terminalWriteLock.unlock();
            finishCancellation(run);
            completeWorkerDrain(run);
        }
    }

    boolean isCancellationRequested(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return run == null || !isInFlight(run.status);
    }

    boolean permitsFinalizedAttachmentCapture(ChatRunExecutionContext context, long assistantMessageId) {
        Run run = exactRun(context);
        if (!isOwner(run, context)) return false;
        synchronized (run.gate) {
            return runs.get(run.sessionId) == run && !run.deletionFence
                    && run.answerReceipt != null && Long.valueOf(assistantMessageId).equals(run.answerReceipt.messageId())
                    && (run.status == Status.DONE || (run.status == Status.COMMITTING && leaseValid(run)));
        }
    }

    boolean claimContextPreparation(ChatRunExecutionContext context, String taskId, String version) {
        Run run = exactRun(context);
        if (run == null || taskId == null || version == null) return false;
        synchronized (run.gate) {
            if (!isOwner(run, context) || !isInFlight(run.status) || !leaseValid(run) || run.deletionFence
                    || run.contextPreparationTaskId != null) return false;
            run.contextPreparationTaskId = taskId;
            run.contextPreparationVersion = version;
            return true;
        }
    }

    boolean adoptContextPreparation(ChatRunExecutionContext context, String taskId, String version) {
        Run run = exactRun(context);
        if (run == null || taskId == null || version == null) return false;
        synchronized (run.gate) {
            if (!isOwner(run, context) || !isInFlight(run.status) || !leaseValid(run) || run.deletionFence
                    || run.contextPreparationAdopted || !taskId.equals(run.contextPreparationTaskId)
                    || !version.equals(run.contextPreparationVersion)) return false;
            run.contextPreparationAdopted = true;
            return true;
        }
    }

    boolean mayRunContextPreparation(ChatRunExecutionContext context, String taskId, String version) {
        Run run = exactRun(context);
        if (run == null || taskId == null || version == null) return false;
        synchronized (run.gate) {
            return isOwner(run, context) && isInFlight(run.status) && leaseValid(run) && !run.deletionFence
                    && !run.contextPreparationAdopted && taskId.equals(run.contextPreparationTaskId)
                    && version.equals(run.contextPreparationVersion);
        }
    }

    boolean admitCall(ChatRunExecutionContext context, Runnable onAdmitted) {
        Run run = exactRun(context);
        if (run == null) return false;
        synchronized (run.gate) {
            if (!isInFlight(run.status) || !leaseValid(run)) {
                log.info("[LLM_CALL_BLOCKED] runHash={} boundary=application_admission reason=run_not_active",
                        context.redactedRunIdentity());
                return false;
            }
            onAdmitted.run();
            return true;
        }
    }

    boolean bindPersistedUserMessage(ChatRunExecutionContext context, Long id) {
        Run run = exactRun(context);
        if (run == null || id == null || id <= 0) return false;
        synchronized (run.gate) {
            if (!isOwner(run, context) || !isInFlight(run.status) || !leaseValid(run) || run.deletionFence
                    || (run.persistedUserMessageId != null && !run.persistedUserMessageId.equals(id))) return false;
            run.persistedUserMessageId = id;
            return true;
        }
    }
    Long persistedUserMessageId(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) return null;
        synchronized (run.gate) {
            return isOwner(run, context) && isInFlight(run.status) && leaseValid(run) && !run.deletionFence
                    ? run.persistedUserMessageId : null;
        }
    }
    boolean rememberUnderstandingIntent(ChatRunExecutionContext context,
            com.example.lms.service.understanding.UnderstandingCommitService.Intent intent) {
        Run run = exactRun(context);
        if (run == null || intent == null) return false;
        synchronized (run.gate) {
            if (!isOwner(run, context) || !isInFlight(run.status) || !leaseValid(run) || run.deletionFence
                    || !run.runId.equals(intent.originalRunId()) || !intent.scope().matchesSession(run.sessionId)
                    || !java.util.Objects.equals(run.persistedUserMessageId, intent.userId())
                    || (run.understandingIntent != null && !run.understandingIntent.equals(intent))) return false;
            run.understandingIntent = intent;
            return true;
        }
    }
    java.util.Optional<com.example.lms.service.understanding.UnderstandingCommitService.Intent> understandingIntent(
            ChatRunExecutionContext context) {
        Run run = exactRun(context);
        if (run == null) return java.util.Optional.empty();
        synchronized (run.gate) {
            return isOwner(run, context) && isInFlight(run.status) && leaseValid(run) && !run.deletionFence
                    ? java.util.Optional.ofNullable(run.understandingIntent) : java.util.Optional.empty();
        }
    }

    void observeCancellation(ChatRunExecutionContext context, String id, java.util.function.LongConsumer observer) {
        registerCancellationObserver(context, id, observer);
    }

    boolean registerCancellationObserver(ChatRunExecutionContext context, String id, java.util.function.LongConsumer observer) {
        Run run = exactRun(context);
        if (run == null || id == null || observer == null) return false;
        synchronized (run.gate) {
            if (run.cancellationAcceptedAtEpochMs > 0) {
                notifyCancellationObserver(observer, run.cancellationAcceptedAtEpochMs);
                return true;
            } else if (run.cancellationObservers.size() < 8 && isInFlight(run.status)) {
                return run.cancellationObservers.putIfAbsent(id, observer) == null;
            }
            return false;
        }
    }

    void removeCancellationObserver(ChatRunExecutionContext context, String id, java.util.function.LongConsumer expected) {
        Run run = exactRun(context);
        if (run == null) return;
        synchronized (run.gate) {
            run.cancellationObservers.remove(id, expected);
        }
    }

    private static void notifyCancellationObserver(java.util.function.LongConsumer observer, long at) {
        try { observer.accept(at); } catch (RuntimeException ignored) {
            // Observation cannot prevent exact-run cancellation.
        System.getLogger(ChatRunRegistry.class.getName()).log(System.Logger.Level.DEBUG,"cancellation observer notify failed; exact-run cancellation unchanged",ignored);}
    }

    boolean permitsEmission(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return run != null && isInFlight(run.status) && leaseValid(run);
    }

    boolean claimCodexSearch(ChatRunExecutionContext context) {
        Run run = exactRun(context);
        return isOwner(run, context) && isInFlight(run.status) && leaseValid(run)
                && run.codexSearchClaimed.compareAndSet(false, true);
    }

    boolean registerProducerSink(ChatRunExecutionContext context,
                                 Sinks.Many<ServerSentEvent<ChatStreamEvent>> sink) {
        Run run = exactRun(context);
        if (!isOwner(run, context) || sink == null || sink == run.sink) {
            return false;
        }
        synchronized (run.gate) {
            if (!isInFlight(run.status)) {
                sink.tryEmitComplete();
                return false;
            }
            if (run.producerSink != null && run.producerSink != sink) {
                return false;
            }
            run.producerSink = sink;
            touchProgress(run);
            return true;
        }
    }

    boolean unregisterProducerSink(ChatRunExecutionContext context,
                                   Sinks.Many<ServerSentEvent<ChatStreamEvent>> expectedSink) {
        Run run = exactRun(context);
        if (!isOwner(run, context) || expectedSink == null) {
            return false;
        }
        synchronized (run.gate) {
            if (run.producerSink != expectedSink) {
                return false;
            }
            run.producerSink = null;
            touchProgress(run);
            return true;
        }
    }

    boolean emitToProducer(ChatRunExecutionContext context,
                           ServerSentEvent<ChatStreamEvent> event) {
        Run run = exactRun(context);
        if (!isOwner(run, context) || event == null) {
            return false;
        }
        synchronized (run.gate) {
            if (!isInFlight(run.status) || run.producerSink == null) {
                return false;
            }
            boolean emitted = run.producerSink.tryEmitNext(event).isSuccess();
            if (emitted) {
                touchProgress(run);
            }
            return emitted;
        }
    }

    boolean registerCancellationHandle(ChatRunExecutionContext context, Disposable handle) {
        Run run = exactRun(context);
        if (handle == null) {
            return false;
        }
        if (run == null) {
            disposeSafely(handle, "run-missing");
            return false;
        }
        boolean accepted = false;
        boolean disposeRejected = false;
        synchronized (run.gate) {
            if (!isOwner(run, context)) {
                disposeRejected = true;
            } else if (run.cancellationHandle == handle) {
                accepted = run.status == Status.RUNNING || run.status == Status.COMMITTING;
                disposeRejected = run.status == Status.CANCELLING || run.status == Status.CANCELLED;
            } else if (run.status == Status.RUNNING && run.cancellationHandle == null) {
                run.cancellationHandle = handle;
                accepted = true;
            } else if (run.status == Status.RUNNING) {
                disposeRejected = true;
            } else if (run.status == Status.CANCELLING || run.status == Status.CANCELLED) {
                disposeRejected = true;
            }
            if (accepted) {
                touchProgress(run);
            }
        }
        if (!accepted && disposeRejected) {
            disposeSafely(handle, "register-rejected");
        }
        return accepted;
    }

    /**
     * Whether the given session currently has an active run.
     *
     * @param sessionId session identifier
     * @return true if running, false otherwise
     */
    public boolean isRunning(Long sessionId) {
        if (cluster != null) return currentRunToken(sessionId).flatMap(t -> describeExact(sessionId, t))
                .map(v -> isInFlight(v.status())).orElse(false);
        Run r = runs.get(sessionId);
        return r != null && isInFlight(r.status);
    }

    /** Opaque token for the current run; intended for authenticated HTTP state only. */
    public Optional<String> currentRunToken(Long sessionId) {
        if (cluster != null) return cluster.directory().currentToken(sessionId);
        Run run = sessionId == null ? null : runs.get(sessionId);
        return run == null ? Optional.empty() : Optional.of(run.runId);
    }

    public Optional<RunView> describeExact(Long sessionId, String runToken) {
        Run run = exactRun(sessionId, runToken);
        if (run == null && cluster != null) return cluster.describe(sessionId, runToken);
        if (run == null) {
            return Optional.empty();
        }
        boolean current = cluster == null ? runs.get(sessionId) == run
                : cluster.directory().currentToken(sessionId).map(run.runId::equals).orElse(false);
        synchronized (run.gate) {
            return Optional.of(new RunView(run.status, current, outcomeView(run), current ? run.answerReceipt : null));
        }
    }

    public record RoutingView(com.example.lms.routing.RunRoutingSnapshot snapshot,
            List<com.example.lms.routing.RoutingInvocation.Observation> observations,RunOutcomeView outcome,
            com.example.lms.api.SettingsPlanProjection.View pipelineView) {}

    /** Caller must have passed the existing exact-run owner gate; never joins or captures a new policy. */
    public Optional<RoutingView> routingViewForAuthorizedExact(Long sessionId,String runToken) {
        Run run=exactRun(sessionId,runToken);
        if(run==null)return Optional.empty();
        com.example.lms.routing.RunRoutingSnapshot snapshot;
        List<com.example.lms.routing.RoutingInvocation.Observation> observations;
        synchronized(run.routingState){
            snapshot=run.routingSnapshot;
            if(snapshot==null)return Optional.empty();
            observations=run.routingInvocations.values().stream().map(com.example.lms.routing.RoutingInvocation::observation).toList();
        }
        synchronized(run.gate){return Optional.of(new RoutingView(snapshot,observations,outcomeView(run),run.routingPlan));}
    }

    /**
     * Whether the given session was explicitly cancelled and is still in the replay
     * registry.
     *
     * @param sessionId session identifier
     * @return true if the run is marked cancelled, false otherwise
     */
    public boolean isCancelled(Long sessionId) {
        if (cluster != null) return currentRunToken(sessionId).flatMap(t -> describeExact(sessionId, t))
                .map(v -> v.status() == Status.CANCELLED).orElse(false);
        Run r = runs.get(sessionId);
        return r != null && r.status == Status.CANCELLED;
    }

    private boolean cancelRun(
            Run run,
            Runnable beforeTerminal,
            boolean requireUnacknowledged,
            boolean allowCommitting) {
        return cancelRun(run, beforeTerminal, requireUnacknowledged, allowCommitting, List.of());
    }

    private boolean cancelRun(
            Run run,
            Runnable beforeTerminal,
            boolean requireUnacknowledged,
            boolean allowCommitting,
            List<ServerSentEvent<ChatStreamEvent>> terminalEvidence) {
        return cancelRun(run, beforeTerminal, requireUnacknowledged, allowCommitting, terminalEvidence, null);
    }

    private boolean cancelRun(
            Run run, Runnable beforeTerminal, boolean requireUnacknowledged,
            boolean allowCommitting, List<ServerSentEvent<ChatStreamEvent>> terminalEvidence,
            DetachedGuard detachedGuard) {
        if (run == null) {
            return false;
        }
        Disposable cancellationHandle;
        List<java.util.function.LongConsumer> cancellationObservers;
        synchronized (run.gate) {
            boolean cancellable = run.status == Status.RUNNING
                    || (allowCommitting && run.status == Status.COMMITTING);
            boolean detachInvalid = detachedGuard != null && (run.detachedGuard != detachedGuard
                    || run.interactiveSubscribers != 0 || run.terminalEventClaimed
                    || "ok".equals(run.finalEmitResult));
            if (!cancellable || (requireUnacknowledged && run.clientAcknowledged) || detachInvalid) {
                return false;
            }
            run.status = Status.CANCELLING;
            if (detachedGuard != null) {
                run.detachedGuardTriggered = true;
                run.terminalCategory = "TRANSPORT";
                run.terminalCause = "DETACHED_GUARD_EXPIRED";
            } else if (run.deletionFence) {
                run.terminalCategory = "CANCELLATION";
                run.terminalCause = "SESSION_DELETED";
            } else if (run.terminalCause == null) {
                run.terminalCategory = "CANCELLATION";
                run.terminalCause = "USER_CANCELLED";
            }
            clearDetachedGuard(run);
            run.cancellationAcceptedAtEpochMs = System.currentTimeMillis();
            log.info("[LLM_CANCEL_ACCEPTED] runHash={} observedAtEpochMs={} boundary=application_cancellation",
                    SafeRedactor.hashValue(run.runId), run.cancellationAcceptedAtEpochMs);
            cancellationObservers = List.copyOf(run.cancellationObservers.values());
            run.cancellationObservers.clear();
            run.cancellationTerminalEvidence = terminalEvidence;
            touchProgress(run);
            run.clientAcknowledgement.countDown();
            cancellationHandle = run.cancellationHandle;
            run.cancellationHandle = null;
        }
        try {
            cancellationObservers.forEach(observer ->
                    notifyCancellationObserver(observer, run.cancellationAcceptedAtEpochMs));
            if (cancellationHandle != null) {
                disposeSafely(cancellationHandle, "exact-cancel");
            }
            if (beforeTerminal != null) {
                try {
                    beforeTerminal.run();
                } catch (Throwable failure) {
                    synchronized (run.gate) { run.durableDrainUnknown = true; }
                    log.warn("[AWX][chat-run] cancellation terminal action failed type={}",
                            failure.getClass().getSimpleName());
                }
            }
            synchronized (run.gate) {
                return run.status == Status.CANCELLING;
            }
        } finally {
            synchronized (run.gate) { run.cancellationCallbacksComplete = true; }
            finishCancellation(run);
        }
    }

    private void cancelOpenSearchesUnderGate(Run run) {
        // Match only committed operations on this run. Local cancellation says nothing about remote HTTP.
        var open = new java.util.LinkedHashSet<String>();
        for (var event : run.executionEvents) {
            if (!"retrieval:rag".equals(event.actorId()) || event.operationIdHash() == null) continue;
            if ("SEARCH_STARTED".equals(event.eventType())) open.add(event.operationIdHash());
            if ("SEARCH_COMPLETED".equals(event.eventType())) open.remove(event.operationIdHash());
        }
        for (String operation : open) {
            var signal = new ChatStreamEvent.ExecutionEventSignal(
                    "SEARCH_COMPLETED", "CANCELLED", "retrieval:rag", operation,
                    null, null, run.cancellationAcceptedAtEpochMs, null, null, "cancelled", null, null, null);
            var payload = ChatStreamEvent.status(ChatStreamEvent.StatusSignal.of(
                    "rag", "search_cancelled", "검색을 취소했습니다.", null, null, false)).withExecutionEvent(signal);
            long previous = run.nextFrameSeq;
            var event = buildStampedEventUnderGate(run,
                    ServerSentEvent.<ChatStreamEvent>builder(payload).event(payload.type()).build(), ++run.nextFrameSeq);
            if (run.sink.tryEmitNext(event).isSuccess()) {
                recordFinalizedStampedSeqUnderGate(run, previous + 1);
                commitEmittedFrameUnderGate(run, event, previous + 1);
            } else {
                run.nextFrameSeq = previous;
            }
        }
    }

    private void finishCancellation(Run run) {
        synchronized (run.gate) {
            if (run.status != Status.CANCELLING || run.terminalWriteInProgress
                    || !run.cancellationCallbacksComplete) return;
            List<ServerSentEvent<ChatStreamEvent>> terminalEvidence = run.cancellationTerminalEvidence;
            run.cancellationTerminalEvidence = List.of();
            run.status = Status.CANCELLED;
                if (!run.terminalEventClaimed) {
                    run.terminalEventClaimed = true;
                    boolean terminalEvidenceEmitted = false;
                    cancelOpenSearchesUnderGate(run);
                    for (ServerSentEvent<ChatStreamEvent> event : terminalEvidence) {
                        if (event == null) continue;
                        long existingSeq = parseFrameSeq(event.id());
                        long prevNextSeq = run.nextFrameSeq;
                        ServerSentEvent<ChatStreamEvent> toEmit = prepareFrameForEmitUnderGate(run, event, existingSeq);
                        long evSeq = toEmit == null ? 0L : parseFrameSeq(toEmit.id());
                        if (existingSeq > 0L) {
                            run.pendingStampedSeqs.remove(existingSeq);
                            recordFinalizedStampedSeqUnderGate(run, existingSeq);
                        }
                        if (toEmit != null && run.sink.tryEmitNext(toEmit).isSuccess()) {
                            terminalEvidenceEmitted = true;
                            if (evSeq > 0L && evSeq != existingSeq) {
                                recordFinalizedStampedSeqUnderGate(run, evSeq);
                            }
                            commitEmittedFrameUnderGate(run, toEmit, evSeq);
                            if (evSeq > 0L) {
                                run.terminalSeq = evSeq;
                            }
                        } else if (existingSeq <= 0L || evSeq != existingSeq) {
                            run.nextFrameSeq = prevNextSeq;
                        }
                    }
                    if (terminalEvidence.isEmpty()) {
                        long prevNextSeq = run.nextFrameSeq;
                        long cancelSeq = ++run.nextFrameSeq;
                        String cancelCode = run.detachedGuardTriggered
                                ? "detached_guard_expired"
                                : (run.deletionFence ? "session_deleted" : "cancelled");
                        String cancelNarration = run.detachedGuardTriggered
                                ? "클라이언트 연결 유예 시간이 만료되어 스트림 작업을 정리했습니다."
                                : (run.deletionFence
                                        ? "세션 삭제 요청에 따라 실행 중인 작업을 종료했습니다."
                                        : "사용자 중단 요청에 따라 작업을 종료했습니다.");
                        ChatStreamEvent.ExecutionEventSignal cancelExecSignal =
                                new ChatStreamEvent.ExecutionEventSignal(
                                        "TASK_CANCELLED", "CANCELLED", "system", null,
                                        SafeRedactor.hashValue(run.runId), cancelSeq,
                                        System.currentTimeMillis(), null, null, cancelCode, null, null,
                                        cancelNarration);
                        ChatStreamEvent.StatusSignal cancelledSignal = ChatStreamEvent.StatusSignal.of(
                                "stream", "cancelled", "stream cancelled", null, null, true);
                        ChatStreamEvent cancelledPayload = ChatStreamEvent.status(cancelledSignal)
                                .withExecutionEvent(cancelExecSignal);
                        ServerSentEvent<ChatStreamEvent> cancelledEvent =
                                ServerSentEvent.<ChatStreamEvent>builder(cancelledPayload)
                                        .id(Long.toString(cancelSeq))
                                        .event(cancelledPayload.type())
                                        .build();
                        terminalEvidenceEmitted = run.sink.tryEmitNext(cancelledEvent).isSuccess();
                        if (terminalEvidenceEmitted) {
                            recordFinalizedStampedSeqUnderGate(run, cancelSeq);
                            commitEmittedFrameUnderGate(run, cancelledEvent, cancelSeq);
                            run.terminalSeq = cancelSeq;
                        } else {
                            run.nextFrameSeq = prevNextSeq;
                            long traceSeq = run.lastEventSeq > 0L ? run.lastEventSeq : (run.totalExecutionEventCount + 1L);
                            appendExecutionEventUnderGate(
                                    run,
                                    cancelExecSignal.withSeqAndTask(traceSeq, SafeRedactor.hashValue(run.runId)));
                        }
                    }
                    if (terminalEvidenceEmitted) {
                        run.terminalEventCount = 1;
                    }
                } else {
                    run.duplicateSuppressed++;
                }
                if ("pending".equals(run.generationOutcome)) {
                    run.generationOutcome = "cancelled";
                }
                run.terminalReason = run.deletionFence ? "session_deleted" : "cancelled";
                run.sink.tryEmitComplete();
        }
        run.cancellationComplete.countDown();
        scheduleTerminalEvictionOnce(run);
        completeWorkerDrain(run);
    }

    private boolean isOwner(Run run, ChatRunExecutionContext context) {
        return run != null && context != null && context.commitLease() == run.commitLease;
    }

    private void disposeSafely(Disposable handle, String reason) {
        try {
            handle.dispose();
        } catch (Throwable failure) {
            log.warn("[AWX][chat-run] cancellation handle dispose failed reason={} type={}",
                    reason, failure.getClass().getSimpleName());
        }
    }

    private com.abandonware.ai.addons.budget.TimeBudget newAcceptedRunBudget() {
        if (acceptedRunTotalTimeoutMillis < 0L)
            throw new IllegalArgumentException("chat.run.total-timeout-millis must be nonnegative");
        return acceptedRunTotalTimeoutMillis == 0L ? null
                : new com.abandonware.ai.addons.budget.TimeBudget(acceptedRunTotalTimeoutMillis);
    }

    private ChatRunExecutionContext contextFor(Run run, boolean owner) {
        return new ChatRunExecutionContext(
                this,
                run.sessionId,
                run.runId,
                owner ? run.commitLease : null, run.totalExecutionDeadline);
    }

    private Run exactRun(ChatRunExecutionContext context) {
        if (context == null || !context.belongsTo(this)) {
            return null;
        }
        return exactRun(context.sessionId(), context.runId());
    }

    private Run exactRun(Long sessionId, String runToken) {
        if (sessionId == null || runToken == null || runToken.isBlank()) {
            return null;
        }
        Run run = runsByToken.get(runToken);
        return run != null && sessionId.equals(run.sessionId) ? run : null;
    }

    private static boolean isInFlight(Status status) {
        return status == Status.RUNNING || status == Status.COMMITTING;
    }

    private static boolean isTerminal(Status status) {
        return status == Status.DONE || status == Status.CANCELLED;
    }

    // DONE and CANCELLED can both precede the worker's outermost finally.
    private static boolean hasRunningWorker(Run run) {
        return run.workerLifecycle != null && run.workerLifecycle.isRunning();
    }

    private void touchProgress(Run run) {
        long nowMillis = clock.getAsLong();
        if (nowMillis > run.lastProgressMillis) {
            run.lastProgressMillis = nowMillis;
        }
    }

    private static long idleAgeMillis(long nowMillis, long lastProgressMillis) {
        if (nowMillis <= lastProgressMillis) {
            return 0L;
        }
        long elapsed = nowMillis - lastProgressMillis;
        return elapsed >= 0L ? elapsed : Long.MAX_VALUE;
    }

    private static RunOutcomeView outcomeView(Run run) {
        List<Map<String, Object>> retainedEvents = executionEventsMapListUnderGate(run);
        int totalEvents = Math.max(retainedEvents.size(), run.totalExecutionEventCount);
        int omittedEvents = Math.max(0, totalEvents - retainedEvents.size());
        return new RunOutcomeView(
                SafeRedactor.hashValue(run.runId),
                run.generationOutcome,
                run.generationSucceeded,
                run.commitAttempted,
                run.commitAccepted,
                run.commitRejected,
                run.persisted,
                run.persistenceCount,
                run.finalEmitResult,
                run.finalDeliveryAccepted,
                run.finalDeliveryFailureReason,
                run.duplicateSuppressed,
                run.terminalReason,
                run.terminalEventCount,
                Math.max(0L, TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - run.outcomeStartedNanos)),
                run.firstAvailableSeq,
                run.lastEventSeq,
                run.terminalSeq,
                retainedEvents,
                run.terminalCategory,
                run.terminalCause,
                totalEvents,
                omittedEvents);
    }

    private static String boundedReason(String reason, String fallback) {
        if (reason == null || reason.isBlank()) return fallback;
        String normalized = reason.trim().toLowerCase(java.util.Locale.ROOT)
                .replaceAll("[^a-z0-9_.-]", "_");
        return normalized.length() <= 64 ? normalized : normalized.substring(0, 64);
    }

    private void scheduleTerminalEvictionOnce(Run expectedRun) {
        if (expectedRun == null) {
            return;
        }
        synchronized (expectedRun.gate) {
            if (!isTerminal(expectedRun.status) || expectedRun.terminalWriteInProgress
                    || expectedRun.terminalEvictionScheduled || hasRunningWorker(expectedRun)) {
                return;
            }
        }
        finishClusterOwner(expectedRun);
        synchronized (expectedRun.gate) {
            if (expectedRun.terminalEvictionScheduled) return;
            // Retain exact receipts until durable owner finalization; TTL alone cannot erase uncertainty.
            if (expectedRun.clusterTermination != null && !expectedRun.clusterFinalized) return;
            expectedRun.terminalEvictionScheduled = true;
        }
        long delaySeconds = expectedRun.deletionFence
                ? Math.max(1, ttlSeconds)
                : Math.max(0, ttlSeconds);
        evictor.schedule(() -> {
            runsByToken.remove(expectedRun.runId, expectedRun);
            runs.remove(expectedRun.sessionId, expectedRun);
        }, delaySeconds, TimeUnit.SECONDS);
    }
}
