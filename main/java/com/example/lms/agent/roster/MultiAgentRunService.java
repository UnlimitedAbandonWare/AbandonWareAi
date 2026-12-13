package com.example.lms.agent.roster;

import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.trace.SafeRedactor;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.slf4j.MDC;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.CompletionService;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import static com.example.lms.agent.roster.ProductAgent.*;

/** Bounded multi-agent execution. Cancellation never releases capacity before a worker exits. */
@Service
public final class MultiAgentRunService implements AutoCloseable {
    private static final Logger log = LoggerFactory.getLogger(MultiAgentRunService.class);
    private static final int GLOBAL_LIMIT = 6;
    private final ProductAgentRegistry registry;
    private final Semaphore slots = new Semaphore(GLOBAL_LIMIT);
    private final ThreadPoolExecutor workers = new ThreadPoolExecutor(GLOBAL_LIMIT, GLOBAL_LIMIT, 0,
            TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(GLOBAL_LIMIT), runnable -> {
                var thread = new Thread(runnable, "product-agent");
                thread.setDaemon(true);
                return thread;
            }, new ThreadPoolExecutor.AbortPolicy());

    /** Create one application-wide bounded pool for the configured registry. */
    public MultiAgentRunService(ProductAgentRegistry registry) { this.registry = registry; }

    /** Execute one to three unique enabled IDs, preserving requested result ordering. */
    public RunResponse run(RunRequest input) {
        return run(input, null);
    }

    RunResponse run(RunRequest input, com.example.lms.service.AttachmentOwnerIdentity owner) {
        RunRequest request = validate(input);
        String ownerHash = owner == null ? null : owner.hash();
        long started = System.nanoTime();
        ChatRunExecutionContext parentRun = ChatRunExecutionContext.current();
        var parentBudget = ChatRunExecutionContext.requestDeadline();
        long localDeadline = started + TimeUnit.MILLISECONDS.toNanos(request.budgetMs());
        long deadline = parentBudget == null
                ? localDeadline
                : Math.min(localDeadline,
                        started + TimeUnit.MILLISECONDS.toNanos(Math.max(0L, parentBudget.remainingMillis())));
        var completion = new ExecutorCompletionService<AgentResult>(workers);
        var pending = new LinkedHashMap<Future<AgentResult>, WorkerAttempt>();
        var results = new LinkedHashMap<String, AgentResult>();
        for (String id : request.agents()) {
            submit(completion, pending, results, registry.find(id).orElseThrow(), agentRequest(request, ownerHash), deadline, parentRun);
        }
        String cancellationReason = collect(request.mode(), completion, pending, results, deadline, started, parentRun);
        cancelPending(pending, results, cancellationReason, started, parentRun);
        var ordered = request.agents().stream().map(results::get).toList();
        Merged merged = "merge".equals(request.mode()) ? merge(ordered, request, ownerHash, deadline, parentRun) : null;
        long totalMs = elapsed(started);
        for (var result : ordered) {
            log.info("[AWX][agents] id={} status={} ms={}", result.agentId(), result.status(), result.latencyMs());
        }
        return new RunResponse(UUID.randomUUID().toString(), ordered, merged, Map.of("totalMs", totalMs));
    }

    private RunRequest validate(RunRequest input) {
        if (!registry.enabled()) throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "agents_disabled");
        if (input == null || input.agents() == null || input.agents().isEmpty() || input.agents().size() > 3
                || input.message() == null || input.message().isBlank() || input.message().length() > 32000
                || new LinkedHashSet<>(input.agents()).size() != input.agents().size()) {
            throw badRequest("invalid_agent_request");
        }
        String mode = input.mode() == null ? "compare" : input.mode();
        String surface = input.surface() == null ? "api" : input.surface();
        long budgetMs = input.budgetMs() == null ? 30000 : input.budgetMs();
        if (!List.of("compare", "merge", "race").contains(mode)
                || !List.of("api", "chat", "g2", "meta").contains(surface) || budgetMs <= 0 || budgetMs > 45000) {
            throw badRequest("invalid_mode_surface_or_budget");
        }
        for (String id : input.agents()) {
            if (id == null || registry.find(id).isEmpty()) throw badRequest("unknown_or_disabled_agent");
            if (!registry.supports(id, surface)) throw badRequest("unsupported_agent_surface");
        }
        return new RunRequest(List.copyOf(input.agents()), input.message(), mode, surface, budgetMs);
    }

    private record WorkerAttempt(String agentId, String opHash, java.util.concurrent.atomic.AtomicBoolean startedEmitted) {}

    private void submit(CompletionService<AgentResult> completion, Map<Future<AgentResult>, WorkerAttempt> pending,
                        Map<String, AgentResult> results, ProductAgent agent, AgentRequest request, long deadline,
                        ChatRunExecutionContext parentRun) {
        String opHash = "hash:" + SafeRedactor.hash12(agent.id() + ":" + System.nanoTime());
        var attempt = new WorkerAttempt(agent.id(), opHash, new java.util.concurrent.atomic.AtomicBoolean(false));
        try {
            pending.put(completion.submit(() -> execute(agent, request, deadline, parentRun, attempt)), attempt);
        } catch (RejectedExecutionException busy) {
            results.put(agent.id(), AgentResult.failed(agent.id(), "global_capacity_reached", 0));
        }
    }

    private AgentResult execute(ProductAgent agent, AgentRequest request, long deadline, ChatRunExecutionContext parentRun,
                                WorkerAttempt attempt) {
        long started = System.nanoTime();
        if (!slots.tryAcquire()) return AgentResult.failed(agent.id(), "global_capacity_reached", 0);
        Map<String, Object> previousTrace = TraceStore.context();
        Map<String, String> previousMdc = MDC.getCopyOfContextMap();
        TraceStore.installContext(new ConcurrentHashMap<>());
        MDC.clear();
        try {
            if (parentRun != null && parentRun.isCancellationRequested()) {
                return skipped(agent.id(), "request_cancelled", elapsed(started));
            }
            long remaining = deadline - System.nanoTime();
            if (remaining <= 0) return AgentResult.failed(agent.id(), "agent_timeout", elapsed(started));
            if (!agent.available()) return skipped(agent.id(), "agent_unavailable", elapsed(started));
            reportAgentEvent(parentRun, "TOOL_STARTED", agent.id(), "STARTED", "agent_execution",
                    "agent_started", attempt.opHash(), null, null, null, agent.id() + " 에이전트가 하위 분석을 시작했습니다.");
            attempt.startedEmitted().set(true);
            var bounded = new AgentRequest(request.message(), request.history(), request.ownerHash(),
                    request.surface(), Duration.ofNanos(remaining), request.options());
            var result = agent.run(bounded);
            long tookMs = elapsed(started);
            if (parentRun != null && parentRun.isCancellationRequested()) {
                return skipped(agent.id(), "request_cancelled", tookMs);
            }
            if (System.nanoTime() > deadline) {
                return AgentResult.failed(agent.id(), "agent_timeout", tookMs);
            }
            if (result == null) {
                return AgentResult.failed(agent.id(), "agent_empty_result", tookMs);
            }
            return new AgentResult(agent.id(), result.status(), result.text(), result.citations(), result.provider(),
                    result.model(), tookMs, result.reasonCode(), result.trace());
        } catch (RuntimeException failure) {
            String reason = PromptAgent.failureReason(failure);
            String normalized = "provider_error".equals(reason) ? "agent_error" : reason;
            return AgentResult.failed(agent.id(), normalized, elapsed(started));
        } finally {
            try {
                TraceStore.installContext(previousTrace);
                if (previousMdc == null) MDC.clear();
                else MDC.setContextMap(previousMdc);
            } finally {
                slots.release();
            }
        }
    }

    private static void reportAgentEvent(ChatRunExecutionContext parentRun, String eventType, String agentId,
                                         String lifecycleState, String stage, String reasonCode, String opHash,
                                         Integer evidenceCount, Long durationMs, String verdict, String narration) {
        if (parentRun == null) return;
        try {
            String effectiveVerdict = verdict != null ? verdict : reasonCode;
            parentRun.reportExecution(new ChatStreamEvent.ExecutionEventSignal(
                    eventType, lifecycleState, "agent:" + agentId, opHash, null, null,
                    System.currentTimeMillis(), evidenceCount, durationMs, effectiveVerdict,
                    null, null, narration));
        } catch (RuntimeException ignored) {
            // Telemetry never alters multi-agent execution outcomes.
        }
    }

    private String collect(String mode, CompletionService<AgentResult> completion,
                           Map<Future<AgentResult>, WorkerAttempt> pending, Map<String, AgentResult> results,
                           long deadline, long started, ChatRunExecutionContext parentRun) {
        while (!pending.isEmpty()) {
            try {
                if (parentRun != null && parentRun.isCancellationRequested()) return "request_cancelled";
                long remaining = deadline - System.nanoTime();
                if (remaining <= 0) return "agent_timeout";
                var completed = completion.poll(remaining, TimeUnit.NANOSECONDS);
                if (completed == null) return "agent_timeout";
                WorkerAttempt attempt = pending.remove(completed);
                String id = attempt.agentId();
                AgentResult result;
                try { result = completed.get(); }
                catch (java.util.concurrent.ExecutionException failure) {
                    result = AgentResult.failed(id, "agent_error", 0);
                }
                long tookMs = elapsed(started);
                if (parentRun != null && parentRun.isCancellationRequested()) {
                    if (attempt.startedEmitted().get()) {
                        reportAgentEvent(parentRun, "TOOL_FAILED", id, "CANCELLED", "agent_execution",
                                "request_cancelled", attempt.opHash(), null, tookMs, "CANCELLED", null);
                    }
                    results.put(id, skipped(id, "request_cancelled", tookMs));
                    return "request_cancelled";
                }
                if (System.nanoTime() > deadline) {
                    if (attempt.startedEmitted().get()) {
                        reportAgentEvent(parentRun, "TOOL_FAILED", id, "FAILED", "agent_execution",
                                "agent_timeout", attempt.opHash(), null, tookMs, "LATE_AFTER_DEADLINE", null);
                    }
                    results.put(id, AgentResult.failed(id, "agent_timeout", tookMs));
                    return "agent_timeout";
                }
                if (attempt.startedEmitted().get()) {
                    int evidenceCount = result.citations() == null ? 0 : result.citations().size();
                    if (result.ok()) {
                        String state = "PARTIAL".equals(result.status()) ? "PARTIAL" : "COMPLETED";
                        reportAgentEvent(parentRun, "TOOL_COMPLETED", id, state, "agent_execution",
                                result.reasonCode(), attempt.opHash(), evidenceCount, result.latencyMs(), result.status(),
                                id + " 에이전트 분석 결과를 채택했습니다.");
                    } else {
                        String state = "SKIPPED".equals(result.status()) ? "SKIPPED" : "FAILED";
                        reportAgentEvent(parentRun, "TOOL_FAILED", id, state, "agent_execution",
                                result.reasonCode() == null ? "agent_error" : result.reasonCode(), attempt.opHash(),
                                evidenceCount, result.latencyMs(), result.status(), null);
                    }
                }
                results.put(id, result);
                if ("race".equals(mode) && "OK".equals(result.status())) return "race_cancelled";
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
                return "request_cancelled";
            }
        }
        return "agent_timeout";
    }

    private void cancelPending(Map<Future<AgentResult>, WorkerAttempt> pending, Map<String, AgentResult> results,
                               String reason, long started, ChatRunExecutionContext parentRun) {
        pending.forEach((future, attempt) -> {
            future.cancel(true);
            String id = attempt.agentId();
            long tookMs = elapsed(started);
            if (attempt.startedEmitted().get()) {
                String state = "agent_timeout".equals(reason) ? "FAILED"
                        : ("request_cancelled".equals(reason) ? "CANCELLED" : "SKIPPED");
                reportAgentEvent(parentRun, "TOOL_FAILED", id, state, "agent_execution",
                        reason, attempt.opHash(), null, tookMs, reason, null);
            }
            results.put(id, "agent_timeout".equals(reason)
                    ? AgentResult.failed(id, reason, tookMs) : skipped(id, reason, tookMs));
        });
    }

    private Merged merge(List<AgentResult> results, RunRequest request, String ownerHash,
                         long deadline, ChatRunExecutionContext parentRun) {
        var usable = results.stream().filter(AgentResult::ok).filter(r -> !r.text().isBlank())
                .sorted(Comparator.comparing((AgentResult r) -> "OK".equals(r.status())).reversed()
                        .thenComparing(Comparator.comparingInt((AgentResult r) -> r.citations().size()).reversed())
                        .thenComparing(AgentResult::agentId)).toList();
        var citations = usable.stream().flatMap(r -> r.citations().stream()).distinct().toList();
        var judge = registry.find("judge-merge");
        if (!usable.isEmpty() && judge.isPresent() && System.nanoTime() < deadline
                && (parentRun == null || !parentRun.isCancellationRequested())) {
            var history = usable.stream().map(r -> Map.of("role", "assistant", "content", r.text())).toList();
            String judgeOpHash = "hash:" + SafeRedactor.hash12("judge-merge:" + System.nanoTime());
            var judgeAttempt = new WorkerAttempt("judge-merge", judgeOpHash, new java.util.concurrent.atomic.AtomicBoolean(false));
            try {
                var future = workers.submit(() -> execute(judge.get(), new AgentRequest(request.message(), history,
                        ownerHash, request.surface(), Duration.ofNanos(Math.max(1, deadline - System.nanoTime())), Map.of()),
                        deadline, parentRun, judgeAttempt));
                try {
                    var judged = future.get(Math.max(1, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
                    if ((parentRun == null || !parentRun.isCancellationRequested())
                            && System.nanoTime() <= deadline
                            && judged.ok() && !judged.text().isBlank()) {
                        if (judgeAttempt.startedEmitted().get()) {
                            reportAgentEvent(parentRun, "TOOL_COMPLETED", "judge-merge", "COMPLETED", "agent_synthesis",
                                    judged.reasonCode(), judgeOpHash, citations.size(), judged.latencyMs(), "MERGED",
                                    "하위 에이전트 결과를 교차 검토하여 통합 결론을 합성했습니다.");
                        }
                        return new Merged(judged.text(), citations, "judge-merge");
                    }
                } finally { future.cancel(true); }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException
                     | RejectedExecutionException unavailable) {
                // fail-soft: an unavailable or timed-out judge retains all completed agent results.
                log.info("[AWX][agents] id=judge-merge status=SKIPPED reasonCode=judge_unavailable");
            }
            if (judgeAttempt.startedEmitted().get()) {
                reportAgentEvent(parentRun, "TOOL_FAILED", "judge-merge", "SKIPPED", "agent_synthesis",
                        "judge_unavailable", judgeOpHash, null, null, "SKIPPED", null);
            }
        }
        return new Merged(String.join("\n\n", usable.stream().map(AgentResult::text).distinct().toList()),
                citations, "deterministic");
    }

    private static AgentRequest agentRequest(RunRequest request, String ownerHash) {
        return new AgentRequest(request.message(), List.of(), ownerHash, request.surface(),
                Duration.ofMillis(request.budgetMs()), Map.of());
    }

    private static AgentResult skipped(String id, String reason, long latencyMs) {
        return new AgentResult(id, "SKIPPED", "", List.of(), null, null, latencyMs, reason, Map.of());
    }

    private static ResponseStatusException badRequest(String reason) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, reason);
    }

    private static long elapsed(long started) { return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started); }

    /** Cancel this service's workers during Spring shutdown or focused test cleanup. */
    @Override @PreDestroy public void close() { workers.shutdownNow(); }

    /** Public wire request. A single ID is accepted for debugging. */
    public record RunRequest(List<String> agents, String message, String mode, String surface, Long budgetMs) { }
    /** Completed run with stable ordering and total wall-clock milliseconds. */
    public record RunResponse(String runId, List<AgentResult> results, Merged merged, Map<String, Long> timings) { }
    /** Judge or deterministic output with the original evidence references. */
    public record Merged(String text, List<Citation> citations, String judge) { }
}
