package com.example.lms.g2.agent.cli;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Clock;
import java.util.LinkedHashMap;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/** Allowlisted decision records only; raw outputs, exception messages and prompts never enter the log. */
@Component
public final class G2FailoverLog {
    private static final Logger LOG = LoggerFactory.getLogger("awx.g2.failover");
    private static final Set<String> EVENTS = Set.of("PROBE", "ATTEMPT", "OK", "SKIP_OPEN", "FAIL",
            "BREAKER_OPEN", "HALF_OPEN", "FALLBACK");
    private static final Set<String> BACKENDS = Set.of("codex", "agy", "devin", "api", "manager");
    private final ObjectMapper json = new ObjectMapper();
    private final Path file;
    private final Clock clock;
    private final java.util.concurrent.atomic.AtomicLong dropped = new java.util.concurrent.atomic.AtomicLong();
    private final java.util.concurrent.ThreadPoolExecutor sink = new java.util.concurrent.ThreadPoolExecutor(
            1, 1, 30, java.util.concurrent.TimeUnit.SECONDS, new java.util.concurrent.ArrayBlockingQueue<>(128),
            task -> { var thread = new Thread(task, "g2-failover-log"); thread.setDaemon(true); return thread; },
            new java.util.concurrent.ThreadPoolExecutor.AbortPolicy());

    /** Production uses the agreed local NDJSON file; no initialization I/O or provider calls. */
    public G2FailoverLog() { this(Path.of("var/g2-agent/failover.ndjson"), Clock.systemUTC()); }

    G2FailoverLog(Path file, Clock clock) { this.file = file; this.clock = clock; }

    /** Request threads only enqueue bounded, allowlisted metadata; slow disk cannot hold the turn. */
    public void decisionAsync(String sessionKey, String backend, Decision decision) {
        String hash = G2ConversationMemory.sessionKey(sessionKey);
        String safeBackend = BACKENDS.contains(backend) ? backend : "other";
        Decision safe = new Decision(EVENTS.contains(decision.event()) ? decision.event() : "FAIL",
                decision.kind(), decision.exitCode(), Math.max(0, decision.elapsedMs()));
        try { sink.execute(() -> writeDecision(hash, safeBackend, safe)); }
        catch (java.util.concurrent.RejectedExecutionException full) { dropped.incrementAndGet(); }
    }

    public long droppedDecisions() { return dropped.get(); }

    /** Bounded drain for context close and deterministic offline receipts, never a request operation. */
    public void flush() {
        try { sink.submit(() -> {}).get(1, java.util.concurrent.TimeUnit.SECONDS); }
        catch (InterruptedException interrupted) { Thread.currentThread().interrupt(); }
        catch (java.util.concurrent.ExecutionException | java.util.concurrent.TimeoutException
                | java.util.concurrent.RejectedExecutionException unavailable) { /* bounded shutdown only. */ }
    }

    @jakarta.annotation.PreDestroy
    public void close() {
        sink.shutdown();
        try {
            if (!sink.awaitTermination(1, java.util.concurrent.TimeUnit.SECONDS)) {
                dropped.addAndGet(sink.shutdownNow().size());
                sink.awaitTermination(1, java.util.concurrent.TimeUnit.SECONDS);
            }
        } catch (InterruptedException interrupted) {
            dropped.addAndGet(sink.shutdownNow().size());
            Thread.currentThread().interrupt();
        }
    }

    /** Logs one decision; I/O failure is fail-soft and exposes no path or exception text. */
    public void decision(String sessionKey, String backend, Decision decision) {
        writeDecision(G2ConversationMemory.sessionKey(sessionKey), backend, decision);
    }

    private synchronized void writeDecision(String sessionHash, String backend, Decision decision) {
        var fields = new LinkedHashMap<String, Object>();
        fields.put("ts", clock.instant().toString());
        fields.put("sessionHash", sessionHash);
        fields.put("backend", BACKENDS.contains(backend) ? backend : "other");
        fields.put("event", EVENTS.contains(decision.event()) ? decision.event() : "FAIL");
        fields.put("kind", decision.kind() == null ? null : decision.kind().name());
        fields.put("exitCode", decision.exitCode());
        fields.put("elapsedMs", Math.max(0, decision.elapsedMs()));
        try {
            String line = json.writeValueAsString(fields);
            LOG.info("{}", line);
            try {
                Path parent = file.toAbsolutePath().getParent();
                if (parent != null) Files.createDirectories(parent);
                Files.writeString(file, line + "\n", StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            } catch (IOException | SecurityException unavailable) {
                LOG.warn("g2_failover_file_unavailable");
            }
        } catch (JsonProcessingException impossible) { LOG.warn("g2_failover_record_unavailable"); }
    }

    /** All fields are enums, fixed event names or numeric process metadata. */
    public record Decision(String event, BackendFailure.Kind kind, Integer exitCode, long elapsedMs) { }
}
