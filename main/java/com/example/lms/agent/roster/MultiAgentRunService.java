package com.example.lms.agent.roster;

import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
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
        RunRequest request = validate(input);
        long started = System.nanoTime();
        long deadline = started + TimeUnit.MILLISECONDS.toNanos(request.budgetMs());
        var completion = new ExecutorCompletionService<AgentResult>(workers);
        var pending = new LinkedHashMap<Future<AgentResult>, String>();
        var results = new LinkedHashMap<String, AgentResult>();
        for (String id : request.agents()) {
            submit(completion, pending, results, registry.find(id).orElseThrow(), agentRequest(request), deadline);
        }
        String cancellationReason = collect(request.mode(), completion, pending, results, deadline);
        cancelPending(pending, results, cancellationReason, started);
        var ordered = request.agents().stream().map(results::get).toList();
        Merged merged = "merge".equals(request.mode()) ? merge(ordered, request, deadline) : null;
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

    private void submit(CompletionService<AgentResult> completion, Map<Future<AgentResult>, String> pending,
                        Map<String, AgentResult> results, ProductAgent agent, AgentRequest request, long deadline) {
        try {
            pending.put(completion.submit(() -> execute(agent, request, deadline)), agent.id());
        } catch (RejectedExecutionException busy) {
            results.put(agent.id(), AgentResult.failed(agent.id(), "global_capacity_reached", 0));
        }
    }

    private AgentResult execute(ProductAgent agent, AgentRequest request, long deadline) {
        long started = System.nanoTime();
        if (!slots.tryAcquire()) return AgentResult.failed(agent.id(), "global_capacity_reached", 0);
        try {
            long remaining = deadline - System.nanoTime();
            if (remaining <= 0) return AgentResult.failed(agent.id(), "agent_timeout", elapsed(started));
            if (!agent.available()) return skipped(agent.id(), "agent_unavailable", elapsed(started));
            var bounded = new AgentRequest(request.message(), request.history(), request.ownerHash(),
                    request.surface(), Duration.ofNanos(remaining), request.options());
            var result = agent.run(bounded);
            if (result == null) return AgentResult.failed(agent.id(), "agent_empty_result", elapsed(started));
            return new AgentResult(agent.id(), result.status(), result.text(), result.citations(), result.provider(),
                    result.model(), elapsed(started), result.reasonCode(), result.trace());
        } catch (RuntimeException failure) {
            String reason = PromptAgent.failureReason(failure);
            return AgentResult.failed(agent.id(), "provider_error".equals(reason) ? "agent_error" : reason, elapsed(started));
        } finally {
            slots.release();
        }
    }

    private String collect(String mode, CompletionService<AgentResult> completion,
                           Map<Future<AgentResult>, String> pending, Map<String, AgentResult> results, long deadline) {
        while (!pending.isEmpty()) {
            try {
                long remaining = deadline - System.nanoTime();
                if (remaining <= 0) return "agent_timeout";
                var completed = completion.poll(remaining, TimeUnit.NANOSECONDS);
                if (completed == null) return "agent_timeout";
                String id = pending.remove(completed);
                AgentResult result;
                try { result = completed.get(); }
                catch (java.util.concurrent.ExecutionException failure) {
                    result = AgentResult.failed(id, "agent_error", 0);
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

    private void cancelPending(Map<Future<AgentResult>, String> pending, Map<String, AgentResult> results,
                               String reason, long started) {
        pending.forEach((future, id) -> {
            future.cancel(true);
            results.put(id, "agent_timeout".equals(reason)
                    ? AgentResult.failed(id, reason, elapsed(started)) : skipped(id, reason, elapsed(started)));
        });
    }

    private Merged merge(List<AgentResult> results, RunRequest request, long deadline) {
        var usable = results.stream().filter(AgentResult::ok).filter(r -> !r.text().isBlank())
                .sorted(Comparator.comparing((AgentResult r) -> "OK".equals(r.status())).reversed()
                        .thenComparing(Comparator.comparingInt((AgentResult r) -> r.citations().size()).reversed())
                        .thenComparing(AgentResult::agentId)).toList();
        var citations = usable.stream().flatMap(r -> r.citations().stream()).distinct().toList();
        var judge = registry.find("judge-merge");
        if (!usable.isEmpty() && judge.isPresent() && System.nanoTime() < deadline) {
            var history = usable.stream().map(r -> Map.of("role", "assistant", "content", r.text())).toList();
            try {
                var future = workers.submit(() -> execute(judge.get(), new AgentRequest(request.message(), history,
                        null, request.surface(), Duration.ofNanos(Math.max(1, deadline - System.nanoTime())), Map.of()), deadline));
                try {
                    var judged = future.get(Math.max(1, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
                    if (judged.ok() && !judged.text().isBlank()) return new Merged(judged.text(), citations, "judge-merge");
                } finally { future.cancel(true); }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            } catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException
                     | RejectedExecutionException unavailable) {
                // fail-soft: an unavailable or timed-out judge retains all completed agent results.
                log.info("[AWX][agents] id=judge-merge status=SKIPPED reasonCode=judge_unavailable");
            }
        }
        return new Merged(String.join("\n\n", usable.stream().map(AgentResult::text).distinct().toList()),
                citations, "deterministic");
    }

    private static AgentRequest agentRequest(RunRequest request) {
        return new AgentRequest(request.message(), List.of(), null, request.surface(),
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
