package com.example.lms.g2.agent.cli;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.device.DeviceSurfaceKind;
import com.example.lms.device.DeviceSurfaceProfile;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.infra.exec.ContextPropagation;
import jakarta.annotation.PreDestroy;
import java.time.Clock;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.Semaphore;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.locks.ReentrantLock;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Bounded G2 failover with one server memory above every backend; shared safely across requests. */
@Component
public final class G2ConversationManager implements AutoCloseable {
    private static final String PERSONA = "\uc790\uc5f0\uc2a4\ub7ec\uc6b4 \ud55c\uad6d\uc5b4\ub85c \ub300\ud654\ud558\uc138\uc694. \uc55e\uc120 \ub300\ud654\uc758 \ub9e5\ub77d\uc744 \uc774\uc5b4\uc11c "
            + "\uc9c8\ubb38\uc5d0 \uc9c1\uc811 \ub2f5\ud558\uace0, \ud544\uc694\ud55c \uacbd\uc6b0 \uc6f9\uc5d0\uc11c \ud655\uc778\ud558\uc138\uc694. \ud655\uc778\ud558\uc9c0 \ubabb\ud55c \uc0ac\uc2e4\uc740 \uc9e7\uac8c \uad6c\ubd84\ud558\uc138\uc694. "
            + "\uc548\uacbd\uc5d0\uc11c \uc77d\uae30 \uc27d\uac8c \ud575\uc2ec\ubd80\ud130 \ub9d0\ud558\uace0 URL\uc774\ub098 \ucd9c\ucc98 \ubaa9\ub85d\uc740 \ud45c\uc2dc\ud558\uc9c0 \ub9c8\uc138\uc694.";
    private static final String RICH_SURFACE_PERSONA = "자연스러운 한국어로 대화하세요. 앞선 대화의 맥락을 이어서 "
            + "질문에 직접 답하고, 필요한 경우 웹에서 확인하세요. 확인하지 못한 사실은 짧게 구분하세요. "
            + "스마트폰 화면에서 읽기 편하게 핵심부터 정리하고, 필요하면 코드 블록·목록·확인된 출처 URL을 포함하세요.";
    private final G2CliProperties properties;
    private final G2ConversationMemory memory;
    private final G2FailoverLog log;
    private final G2CircuitBreaker breaker;
    private final Clock clock;
    private final Map<String, G2CliBackend> backends;
    private final Semaphore turns;
    private final ThreadPoolExecutor workers;
    private final ThreadPoolExecutor apiWorkers;
    /** Uses the same configured release limits as the evidence pipeline. */
    @Value("${awx.g2.agent.answer.max-chars:600}")
    private int maxAnswerChars = 600;
    @Value("${awx.g2.agent.answer.max-lines:10}")
    private int maxAnswerLines = 10;
    private final ReentrantLock[] sessionLocks = new ReentrantLock[64];

    /** Spring supplies registered adapters; API is forced to the end of the configured order. */
    @Autowired
    public G2ConversationManager(G2CliProperties properties, G2ConversationMemory memory,
            G2FailoverLog log, List<G2CliBackend> backends) {
        this(properties, memory, log, backends, Clock.systemUTC());
    }

    G2ConversationManager(G2CliProperties properties, G2ConversationMemory memory,
            G2FailoverLog log, List<G2CliBackend> backends, Clock clock) {
        this.properties = properties;
        this.memory = memory;
        this.log = log;
        this.clock = clock;
        this.breaker = new G2CircuitBreaker(clock, properties.getBreaker());
        var registered = new LinkedHashMap<String, G2CliBackend>();
        for (G2CliBackend backend : backends) {
            if (registered.putIfAbsent(backend.id(), backend) != null)
                throw new IllegalArgumentException("duplicate_g2_backend");
        }
        this.backends = Map.copyOf(registered);
        int concurrency = properties.getConcurrency();
        turns = new Semaphore(concurrency);
        workers = new ThreadPoolExecutor(concurrency, concurrency, 30, TimeUnit.SECONDS,
                new ArrayBlockingQueue<>(concurrency), task -> {
                    Thread thread = new Thread(task, "g2-conversation");
                    thread.setDaemon(true);
                    return thread;
                }, new ThreadPoolExecutor.AbortPolicy());
        // Timed-out API calls retain their own bounded worker until actual completion, without
        // interrupting JDBC or occupying a CLI slot. No API backlog accumulates behind them.
        apiWorkers = new ThreadPoolExecutor(concurrency, concurrency, 30, TimeUnit.SECONDS,
                new java.util.concurrent.SynchronousQueue<>(), task -> {
                    Thread thread = new Thread(task, "g2-api-fallback");
                    thread.setDaemon(true);
                    return thread;
                }, new ThreadPoolExecutor.AbortPolicy());
        for (int index = 0; index < sessionLocks.length; index++) sessionLocks[index] = new ReentrantLock();
    }

    /** Answers a question using only the credential-derived server session key. */
    public G2CliBackend.Answer answer(String sessionKey, String question) {
        var request = new ChatRequestDto();
        request.setMessage(question);
        return answer(sessionKey, request);
    }

    /** Retains admitted settings for API fallback; client-supplied history is never consumed here. */
    public G2CliBackend.Answer answer(String sessionKey, ChatRequestDto admitted) {
        return answer(sessionKey, admitted, false, null);
    }

    /** Surface-aware dispatch for authenticated non-G2 companions (e.g. Dabark smartphone). */
    public G2CliBackend.Answer answer(String sessionKey, ChatRequestDto admitted, DeviceSurfaceProfile surface) {
        return answer(sessionKey, admitted, false, surface);
    }

    /** The Even Custom Agent voice entry keeps conversation memory on the existing RAG backend. */
    public G2CliBackend.Answer answerGrounded(String sessionKey, ChatRequestDto admitted) {
        return answer(sessionKey, admitted, true, null);
    }

    private G2CliBackend.Answer answer(String sessionKey, ChatRequestDto admitted, boolean apiOnly, DeviceSurfaceProfile surface) {
        var deadline = new Deadline(clock, effectiveBudget());
        ReentrantLock lock = sessionLocks[Math.floorMod(sessionKey.hashCode(), sessionLocks.length)];
        if (!turns.tryAcquire()) return fallback(sessionKey, deadline, BackendFailure.Kind.UNAVAILABLE);
        try {
            if (!lock.tryLock()) return fallback(sessionKey, deadline, BackendFailure.Kind.UNAVAILABLE);
            try {
                String question = G2DataRedactor.redact(admitted.getMessage());
                boolean richSurface = surface != null
                        && surface.kind() != DeviceSurfaceKind.EVEN_G2
                        && (surface.allowUrls() || surface.supportsRichMarkdown());
                String persona = richSurface ? RICH_SURFACE_PERSONA : PERSONA;
                var turn = new G2CliBackend.Turn(sessionKey, question, memory.recent(sessionKey), persona,
                        needsFreshFacts(question));
                return walk(turn, admitted, deadline, apiOnly ? List.of("api") : order(), surface, richSurface);
            } finally { lock.unlock(); }
        } finally { turns.release(); }
    }

    private G2CliBackend.Answer walk(G2CliBackend.Turn turn, ChatRequestDto admitted, Deadline deadline,
            List<String> backendOrder, DeviceSurfaceProfile surface, boolean richSurface) {
        // Captured at admission: a revoke/reissue before commit advances the credential epoch.
        final long memoryEpoch = memory.admit(turn.sessionKey());
        for (String id : backendOrder) {
            if (Thread.currentThread().isInterrupted()) break;
            long available = deadline.remaining() - ("api".equals(id) ? 0 : properties.getApiReserveMs());
            if (available <= 0) continue;
            G2CircuitBreaker.Lease lease = breaker.acquireLease(id);
            // 최후순위 api는 브레이커가 게이트하지 않는다: OPEN 상태만 기록하고 항상 시도한다.
            if (lease == null && "api".equals(id)) record(turn, id, "BREAKER_OPEN", null, deadline);
            else if (lease == null) { record(turn, id, "SKIP_OPEN", null, deadline); continue; }
            else if (lease.state() == G2CircuitBreaker.State.HALF_OPEN) record(turn, id, "HALF_OPEN", null, deadline);
            G2CliBackend backend = backends.get(id);
            try {
                if (backend == null) throw failure(BackendFailure.Kind.UNAVAILABLE);
                Deadline attempt = new Deadline(clock, Math.min(properties.getMaxAttemptMs(), available));
                record(turn, id, "PROBE", null, deadline);
                var health = run(backend::probe, Math.min(2_000, attempt.remaining()), true);
                if (health == null || !health.available()) throw failure(BackendFailure.Kind.UNAVAILABLE);
                long timeout = Math.min(attempt.remaining(), deadline.remaining()
                        - ("api".equals(id) ? 0 : properties.getApiReserveMs()));
                if (timeout <= 0) throw failure(BackendFailure.Kind.TIMEOUT);
                record(turn, id, "ATTEMPT", null, deadline);
                var answer = run(() -> backend instanceof ApiPipelineBackend api
                        ? api.answer(turn, Duration.ofMillis(timeout), admitted, surface)
                        : backend.answer(turn, Duration.ofMillis(timeout)), timeout, !"api".equals(id));
                if (deadline.remaining() <= 0) throw failure(BackendFailure.Kind.TIMEOUT);
                if (answer == null || answer.content() == null || answer.content().isBlank())
                    throw failure(BackendFailure.Kind.BAD_OUTPUT);
                if (G2DataRedactor.sensitive(answer.content())) throw failure(BackendFailure.Kind.BAD_OUTPUT);
                String content = formatManagedOutput(answer.content(), surface, richSurface);
                if (content.isBlank()) throw failure(BackendFailure.Kind.BAD_OUTPUT);
                var released = new G2CliBackend.Answer(content, answer.backendId(), answer.model(),
                        answer.elapsedMs(), answer.fallbackReason(), answer.usedEvidenceIds());
                if (released.memoryEligible()) { if (lease != null) breaker.success(lease); else breaker.success(id); }
                else if (noteFailure(lease, id, BackendFailure.Kind.BAD_OUTPUT) == G2CircuitBreaker.State.OPEN)
                    record(turn, id, "BREAKER_OPEN", null, deadline);
                record(turn, id, released.memoryEligible() ? "OK" : "FALLBACK", null, deadline);
                if (deadline.remaining() <= 0) throw failure(BackendFailure.Kind.TIMEOUT);
                if (released.memoryEligible()) {
                    memory.commit(turn.sessionKey(), memoryEpoch, turn.question(), answer.recallContent());
                }
                return released;
            } catch (BackendFailure failed) {
                record(turn, id, "FAIL", failed, deadline);
                if (noteFailure(lease, id, failed.kind()) == G2CircuitBreaker.State.OPEN)
                    record(turn, id, "BREAKER_OPEN", failed, deadline);
            } finally { if (lease != null) breaker.release(lease); }
        }
        return fallback(turn.sessionKey(), deadline, null);
    }

    private <T> T run(Callable<T> action, long timeoutMs, boolean interruptOnTimeout) throws BackendFailure {
        if (timeoutMs <= 0) throw failure(BackendFailure.Kind.TIMEOUT);
        Future<T> future;
        try { future = (interruptOnTimeout ? workers : apiWorkers).submit(ContextPropagation.wrapCallable(action)); }
        catch (RejectedExecutionException full) { throw failure(BackendFailure.Kind.UNAVAILABLE); }
        try { return future.get(timeoutMs, TimeUnit.MILLISECONDS); }
        catch (TimeoutException timedOut) {
            future.cancel(interruptOnTimeout);
            throw failure(BackendFailure.Kind.TIMEOUT);
        } catch (InterruptedException interrupted) {
            future.cancel(interruptOnTimeout);
            Thread.currentThread().interrupt();
            throw failure(BackendFailure.Kind.SHUTDOWN);
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof BackendFailure classified) throw classified;
            // Never copy an arbitrary exception's potentially sensitive message into diagnostics.
            throw failure(BackendFailure.Kind.OTHER);
        }
    }

    private long effectiveBudget() {
        long budget = properties.getTotalBudgetMs();
        var inherited = TimeBudgetContext.get();
        return inherited == null ? budget : Math.min(budget, inherited.remainingMillis());
    }

    private List<String> order() {
        var order = new LinkedHashSet<String>();
        if (properties.isEnabled()) for (String id : properties.getOrder()) {
            if (List.of("codex", "devin").contains(id)) order.add(id);
        }
        order.add("api");
        return List.copyOf(order);
    }

    private G2CliBackend.Answer fallback(String key, Deadline deadline, BackendFailure.Kind kind) {
        log.decisionAsync(key, "api", new G2FailoverLog.Decision("FALLBACK", kind, null, deadline.elapsed()));
        return ApiPipelineBackend.fallback();
    }

    private void record(G2CliBackend.Turn turn, String id, String event, BackendFailure failure, Deadline deadline) {
        log.decisionAsync(turn.sessionKey(), id, new G2FailoverLog.Decision(event,
                failure == null ? null : failure.kind(), failure == null ? null : failure.exitCode(), deadline.elapsed()));
    }

    /** 리스 없이 진행된 최후순위 시도의 실패도 브레이커 통계에 반영한다. */
    private G2CircuitBreaker.State noteFailure(G2CircuitBreaker.Lease lease, String id, BackendFailure.Kind kind) {
        return lease == null ? breaker.failure(id, kind) : breaker.failure(lease, kind);
    }

    private static BackendFailure failure(BackendFailure.Kind kind) {
        return new BackendFailure(kind, "g2_backend_failure", null);
    }

    /** Stops only this manager's daemon workers when its Spring context closes. */
    @Override @PreDestroy public void close() { workers.shutdownNow(); apiWorkers.shutdown(); log.flush(); }

    private String formatManagedOutput(String raw, DeviceSurfaceProfile surface, boolean richSurface) {
        if (raw == null || raw.isBlank()) return "";
        if (richSurface && surface != null) {
            String stripped = G2DataRedactor.redact(raw).replace("\r\n", "\n").replace('\r', '\n').strip();
            int lineCap = surface.maxPreferredLines() > 0 ? surface.maxPreferredLines() : 32;
            String[] lines = stripped.split("\n", -1);
            if (lines.length > lineCap) {
                stripped = String.join("\n", java.util.Arrays.copyOf(lines, lineCap)).stripTrailing();
            }
            int charCap = surface.maxPreferredChars() > 0 ? surface.maxPreferredChars() : 1600;
            if (stripped.length() > charCap) {
                stripped = stripped.substring(0, Math.max(1, charCap - 3)).stripTrailing() + "...";
            }
            return stripped;
        }
        boolean nonG2Surface = surface != null && surface.kind() != DeviceSurfaceKind.EVEN_G2;
        int charCap = (nonG2Surface && surface.maxPreferredChars() > 0)
                ? surface.maxPreferredChars() : maxAnswerChars;
        int lineCap = (nonG2Surface && surface.maxPreferredLines() > 0)
                ? surface.maxPreferredLines() : maxAnswerLines;
        return com.example.lms.g2.agent.G2CitationFormatter.format(
                raw, List.of(), charCap, lineCap);
    }

    /** Cheap, bounded policy; ordinary explanation/follow-up turns do not acquire web tools. */
    static boolean needsFreshFacts(String question) {
        if (question == null) return false;
        String bounded = question.substring(0, Math.min(4_000, question.length()));
        if (com.example.lms.gptsearch.decision.SearchDecisionService.isExplicitAutoSearchOptOut(bounded)) return false;
        return java.util.regex.Pattern.compile("(?iu)\\b(?:latest|news|price|weather|today|current|now|202[4-9]|20[3-9]\\d)\\b|지금|오늘|최근|최신|뉴스|가격|날씨|(?:202[4-9]|20[3-9]\\d)년?")
                .matcher(bounded).find();
    }

    private final class Deadline {
        private final long startedMs = clock.millis();
        private final long startedNs = System.nanoTime();
        private final long budget;
        private Deadline(Clock ignored, long budget) { this.budget = Math.max(0, budget); }
        private long elapsed() { return Math.max(clock.millis() - startedMs, (System.nanoTime() - startedNs) / 1_000_000); }
        private long remaining() { return Math.max(0, budget - elapsed()); }
    }
}
