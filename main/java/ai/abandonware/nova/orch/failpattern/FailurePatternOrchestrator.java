package ai.abandonware.nova.orch.failpattern;

import ai.abandonware.nova.config.NovaFailurePatternProperties;
import com.example.lms.search.TraceStore;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.debug.DebugEventStore;
import com.example.lms.debug.DebugEventLevel;
import com.example.lms.debug.DebugProbeType;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.core.registry.EntryAddedEvent;
import io.github.resilience4j.core.registry.EntryRemovedEvent;
import io.github.resilience4j.core.registry.EntryReplacedEvent;
import io.github.resilience4j.core.registry.RegistryEventConsumer;
import org.slf4j.MDC;

import java.io.BufferedReader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Central coordinator:
 * log-pattern -> metrics + JSONL + cooldown.
 *
 * <p>This is intentionally "weakly coupled":
 * it only observes logs / files and adjusts order through an AOP aspect.
 *
 * <p>Policy note: cooldown weighting uses linear/escalated threshold policy,
 * NOT Boltzmann softmax temperature. {@code RawMatrixBuffer}
 * ({@code com.example.lms.cfvm}) is present for future CFVM integration but is
 * not currently wired to this orchestrator.
 */
public final class FailurePatternOrchestrator {

    private static final String POLICY_DEFAULT = "default";
    private static final String POLICY_LLM_SHORT = "llm_short";
    private static final String POLICY_LLM_ESCALATED = "llm_escalated";

    private final FailurePatternDetector detector;
    private final FailurePatternMetrics metrics;
    private final FailurePatternJsonlWriter jsonlWriter;
    private final FailurePatternCooldownRegistry cooldown;
    private final ObjectMapper om;
    private final NovaFailurePatternProperties props;
    private final DebugEventStore debugEvents;
    private final FailureAlertRelay alertRelay;

    private volatile long lastReloadMs = 0;

    // === In-memory recent matches (for request-scoped feedback / learning) ===
    private static final int RECENT_MAX_DEFAULT = 2048;
    private final ArrayDeque<RecentFailure> recent = new ArrayDeque<>(RECENT_MAX_DEFAULT);
    private final Object recentLock = new Object();

    // === Cooldown meta (for debugging / risk diagnostics) ===
    private final ConcurrentHashMap<String, CooldownMeta> cooldownMetaBySource = new ConcurrentHashMap<>();

    // Adaptive throttle for LLM-adjacent CIRCUIT_OPEN signals.
    private final ConcurrentHashMap<String, CircuitOpenAdaptive> circuitOpenAdaptiveBySource = new ConcurrentHashMap<>();

    public FailurePatternOrchestrator(FailurePatternDetector detector,
                                     FailurePatternMetrics metrics,
                                     FailurePatternJsonlWriter jsonlWriter,
                                     FailurePatternCooldownRegistry cooldown,
                                     ObjectMapper om,
                                     NovaFailurePatternProperties props) {
        this(detector, metrics, jsonlWriter, cooldown, om, props, null);
    }

    public FailurePatternOrchestrator(FailurePatternDetector detector,
                                     FailurePatternMetrics metrics,
                                     FailurePatternJsonlWriter jsonlWriter,
                                     FailurePatternCooldownRegistry cooldown,
                                     ObjectMapper om,
                                     NovaFailurePatternProperties props,
                                     DebugEventStore debugEvents) {
        this(detector, metrics, jsonlWriter, cooldown, om, props, debugEvents,
                new FailureAlertRelay(jsonlWriter, om));
    }

    public FailurePatternOrchestrator(FailurePatternDetector detector,
                                     FailurePatternMetrics metrics,
                                     FailurePatternJsonlWriter jsonlWriter,
                                     FailurePatternCooldownRegistry cooldown,
                                     ObjectMapper om,
                                     NovaFailurePatternProperties props,
                                     DebugEventStore debugEvents,
                                     FailureAlertRelay alertRelay) {
        this.detector = detector;
        this.metrics = metrics;
        this.jsonlWriter = jsonlWriter;
        this.cooldown = cooldown;
        this.om = om;
        this.props = props;
        this.debugEvents = debugEvents;
        this.alertRelay = alertRelay == null ? new FailureAlertRelay(jsonlWriter, om) : alertRelay;

        // Seed once (best-effort)
        reloadFromJsonlIfStale(true);
    }

    public FailureAlertRelay alertRelay() {
        return alertRelay;
    }

    public void onLogEvent(long tsEpochMillis, String logger, String level, String message) {
        if (!props.isEnabled()) {
            return;
        }
        FailurePatternMatch match = detector.detect(logger, message);
        if (match == null) {
            return;
        }

        // 0) keep short in-memory tail for per-request feedback
        rememberRecent(tsEpochMillis, match);
        recordSearchRecoveryTrace(tsEpochMillis, match);

        // 1) metrics
        metrics.increment(match);

        // 2) cooldown decision (for logging + feedback)
        CooldownDecision cd = cooldownDecision(match.kind(), match.source(), tsEpochMillis);
        publishDiagnostic(match, cd, level);

        // 3) JSONL
        if (props.getJsonl().isWriteEnabled()) {
            jsonlWriter.write(new FailurePatternEvent(
                    tsEpochMillis,
                    match.kind(),
                    canonicalSource(match.source()),
                    match.key(),
                    cd.cooldownMs,
                    cd.cooldownPolicy,
                    logger,
                    level,
                    message
            ));
        }

        // 4) feedback: write cooldown
        if (props.getFeedback().isEnabled()) {
            cooldown.recordAt(canonicalSource(match.source()), tsEpochMillis, cd.cooldownMs);
        }

        // 5) deduplicated alert relay (critical auth/billing first hit or >=3 strike escalation)
        if (props.getJsonl().isWriteEnabled() && alertRelay != null) {
            FailureCategory cat = FailureCategory.classify(match.kind(), match.source(), match.key(), message);
            alertRelay.recordFailure(new FailureAlertRelay.IncidentSignal(
                    tsEpochMillis,
                    canonicalSource(match.source()),
                    match.source(),
                    cat,
                    match.key(),
                    "보조 경로 전환으로 응답 계속",
                    cd.cooldownPolicy == null ? "default_fallback" : cd.cooldownPolicy,
                    null,
                    cd.escalated));
        }
    }

    private void publishDiagnostic(FailurePatternMatch match, CooldownDecision cd, String level) {
        if (debugEvents == null) return;
        try {
            String source = canonicalSource(match.source());
            source = switch (source) {
                case "web", "rag", "vector", "kg", "qtx", "llm", "disambig" -> source;
                default -> "unknown";
            };
            // The appender's original message/logger never crosses this boundary.
            debugEvents.emit(DebugProbeType.ORCHESTRATION,
                    "ERROR".equals(level) ? DebugEventLevel.ERROR : DebugEventLevel.WARN,
                    "failure-pattern:" + match.kind().name() + ":" + source,
                    "failure_pattern_detected", "FailurePatternOrchestrator.onLogEvent",
                    Map.of("kind", match.kind(), "source", source,
                            "keyHash", SafeRedactor.hashValue(match.key()),
                            "cooldownMs", cd.cooldownMs, "cooldownPolicy", cd.cooldownPolicy), null);
        } catch (RuntimeException ignored) {
            FailurePatternTrace.traceSkipped("failurePattern.debugEventEmit", ignored);
        }
    }

    public boolean isCoolingDown(String canonicalSource) {
        if (!props.isEnabled()) {
            return false;
        }
        reloadFromJsonlIfStale(false);
        return cooldown.isCoolingDown(canonicalSource(canonicalSource));
    }

    public long remainingMs(String canonicalSource) {
        if (!props.isEnabled()) {
            return 0;
        }
        reloadFromJsonlIfStale(false);
        return cooldown.remainingMs(canonicalSource(canonicalSource));
    }

    /**
     * Request-scoped diagnostics helper: exposes last-known cooldown decision and remainingMs.
     *
     * <p>Intended for TraceStore breadcrumbs / probes (low overhead, best-effort).
     */
    public CooldownView inspectCooldown(String canonicalSource) {
        String src = canonicalSource(canonicalSource);
        reloadFromJsonlIfStale(false);
        long rem = cooldown.remainingMs(src);
        CooldownMeta meta = cooldownMetaBySource.get(src);
        if (meta == null) {
            return new CooldownView(src, rem > 0, rem, 0, null, null, 0, false);
        }
        return new CooldownView(
                src,
                rem > 0,
                rem,
                meta.lastCooldownMs,
                meta.lastCooldownPolicy,
                meta.lastKind == null ? null : meta.lastKind.name(),
                meta.circuitOpenStrikes,
                meta.circuitOpenEscalated
        );
    }

    public List<FailurePatternMatch> recentMatchesSince(long sinceEpochMillis, String sid) {
        if (!props.isEnabled()) {
            return List.of();
        }
        synchronized (recentLock) {
            if (recent.isEmpty()) {
                return List.of();
            }
            List<FailurePatternMatch> out = new ArrayList<>();
            for (RecentFailure rf : recent) {
                if (rf == null) {
                    continue;
                }
                if (rf.tsEpochMillis < sinceEpochMillis) {
                    continue;
                }
                boolean callerHasSid = sid != null && !sid.isBlank();
                boolean eventHasSid = rf.sid != null && !rf.sid.isBlank();
                if (callerHasSid) {
                    if (!eventHasSid || !sid.equals(rf.sid)) {
                        continue;
                    }
                } else if (eventHasSid) {
                    continue;
                }
                out.add(rf.match);
            }
            return out;
        }
    }

    public void recordWebStarvation(String provider, String ladderStage) {
        if (!props.isEnabled()) {
            return;
        }
        long now = System.currentTimeMillis();
        String source = canonicalSearchRecoverySource(provider);
        String stage = canonicalWebStarvationStage(ladderStage);
        FailurePatternMatch match = new FailurePatternMatch(
                FailurePatternKind.WEB_STARVATION,
                source,
                stage);

        rememberRecent(now, match);
        metrics.increment(match);

        TraceStore.put("failpattern.web.starvation.kind", FailurePatternKind.WEB_STARVATION.name());
        TraceStore.put("failpattern.web.starvation.provider", source);
        TraceStore.put("failpattern.web.starvation.ladderStage", stage);
        TraceStore.put("failpattern.web.starvation.lastAtMs", now);
        TraceStore.inc("failpattern.web.starvation.count");
    }

    /**
     * Optional: Resilience4j registry event consumer.
     *
     * <p>Counts OPEN transitions with the same Micrometer counter,
     * and can also feed cooldown when the breaker name maps to known sources.
     */
    public RegistryEventConsumer<CircuitBreaker> resilience4jRegistryEventConsumer() {
        return new RegistryEventConsumer<>() {
            @Override
            public void onEntryAddedEvent(EntryAddedEvent<CircuitBreaker> entryAddedEvent) {
                CircuitBreaker cb = entryAddedEvent.getAddedEntry();
                cb.getEventPublisher().onStateTransition(ev -> {
                    try {
                        var to = ev.getStateTransition().getToState();
                        if (to == CircuitBreaker.State.OPEN || to == CircuitBreaker.State.FORCED_OPEN) {
                            long now = System.currentTimeMillis();
                            String key = safeLower(cb.getName());
                            FailurePatternMatch m = new FailurePatternMatch(
                                    FailurePatternKind.CIRCUIT_OPEN,
                                    inferSourceFromKey(key),
                                    key
                            );
                            metrics.increment(m);
                            rememberRecent(now, m);

                            CooldownDecision cd = cooldownDecision(m.kind(), m.source(), now);

                            if (props.getJsonl().isWriteEnabled()) {
                                jsonlWriter.write(new FailurePatternEvent(
                                        now,
                                        FailurePatternKind.CIRCUIT_OPEN,
                                        canonicalSource(m.source()),
                                        m.key(),
                                        cd.cooldownMs,
                                        cd.cooldownPolicy,
                                        cb.getName(),
                                        "WARN",
                                        "Resilience4j state transition to OPEN"
                                ));
                            }
                            if (props.getFeedback().isEnabled()) {
                                cooldown.recordAt(canonicalSource(m.source()), now, cd.cooldownMs);
                            }
                        }
                    } catch (Exception ignored) {
                        FailurePatternTrace.traceSkipped("failurePattern.registryTransition", ignored);
                    }
                });
            }

            @Override
            public void onEntryRemovedEvent(EntryRemovedEvent<CircuitBreaker> entryRemoveEvent) {
                // no-op
            }

            @Override
            public void onEntryReplacedEvent(EntryReplacedEvent<CircuitBreaker> entryReplacedEvent) {
                // no-op
            }
        };
    }

    private record RecentFailure(long tsEpochMillis, FailurePatternMatch match, String sid) {
    }

    private void rememberRecent(long tsEpochMillis, FailurePatternMatch match) {
        try {
            if (match == null) {
                return;
            }
            String sid = null;
            try {
                sid = MDC.get("sid");
            } catch (Exception ignored) {
                FailurePatternTrace.traceSkipped("failurePattern.mdcSid", ignored);
            }
            synchronized (recentLock) {
                while (recent.size() >= RECENT_MAX_DEFAULT) {
                    recent.removeFirst();
                }
                recent.addLast(new RecentFailure(tsEpochMillis, match, sid));
            }
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failurePattern.rememberRecent", ignored);
        }
    }

    private void recordSearchRecoveryTrace(long tsEpochMillis, FailurePatternMatch match) {
        if (match == null || !isSearchRecoveryKind(match.kind())) {
            return;
        }
        String kind = match.kind().name();
        String reason = canonicalSearchRecoveryReason(match.kind(), match.key());
        String source = canonicalSearchRecoverySource(match.source());

        TraceStore.put("failpattern.searchRecovery.kind", kind);
        TraceStore.put("failpattern.searchRecovery.reason", SafeRedactor.traceLabelOrFallback(reason, "unknown"));
        TraceStore.put("failpattern.searchRecovery.source", source);
        TraceStore.put("failpattern.searchRecovery.lastAtMs", tsEpochMillis);
        TraceStore.context().compute("failpattern.searchRecovery.count", (k, cur) -> {
            Map<String, Long> next = new LinkedHashMap<>();
            if (cur instanceof Map<?, ?> current) {
                copyKnownSearchRecoveryCount(current, next, FailurePatternKind.SEARCH_ZERO_RESULT);
                copyKnownSearchRecoveryCount(current, next, FailurePatternKind.SEARCH_AFTER_FILTER_STARVATION);
                copyKnownSearchRecoveryCount(current, next, FailurePatternKind.EVIDENCE_INSUFFICIENT);
            }
            next.put(kind, next.getOrDefault(kind, 0L) + 1L);
            return Map.copyOf(next);
        });
    }

    private static boolean isSearchRecoveryKind(FailurePatternKind kind) {
        return kind == FailurePatternKind.SEARCH_ZERO_RESULT
                || kind == FailurePatternKind.SEARCH_AFTER_FILTER_STARVATION
                || kind == FailurePatternKind.EVIDENCE_INSUFFICIENT;
    }

    private static void copyKnownSearchRecoveryCount(Map<?, ?> current,
                                                     Map<String, Long> next,
                                                     FailurePatternKind kind) {
        long value = positiveLong(current.get(kind.name()));
        if (value > 0) {
            next.put(kind.name(), value);
        }
    }

    private static String canonicalSearchRecoveryReason(FailurePatternKind kind, String rawReason) {
        String reason = safeLower(rawReason).replace('-', '_').replace('.', '_');
        if (kind == FailurePatternKind.SEARCH_AFTER_FILTER_STARVATION || reason.contains("after_filter")) {
            return "after_filter_starvation";
        }
        if (kind == FailurePatternKind.EVIDENCE_INSUFFICIENT
                || reason.contains("evidence")
                || reason.contains("citation")
                || reason.contains("authority")
                || reason.contains("coverage")
                || reason.contains("insufficient")) {
            return "evidence_insufficient";
        }
        if (kind == FailurePatternKind.SEARCH_ZERO_RESULT
                || reason.contains("zero")
                || reason.contains("empty")
                || reason.contains("no_result")) {
            return "zero_result";
        }
        return "unknown";
    }

    private static String canonicalSearchRecoverySource(String rawSource) {
        String source = safeLower(rawSource).replace('-', '_').replace('.', '_');
        if (source.contains("naver")) {
            return "naver";
        }
        if (source.contains("brave")) {
            return "brave";
        }
        if (source.contains("serpapi") || source.contains("serp_api")) {
            return "serpapi";
        }
        if (source.contains("tavily")) {
            return "tavily";
        }
        if (source.contains("rag") || source.contains("vector")) {
            return "rag";
        }
        if (source.contains("web")) {
            return "web";
        }
        return "unknown";
    }

    private static String canonicalWebStarvationStage(String rawStage) {
        String stage = safeLower(rawStage).replace('-', '_').replace('.', '_');
        if (stage.contains("nofilter_safe") || stage.contains("nofiltersafe")) {
            return "nofilter_safe";
        }
        if (stage.contains("cache_only") || stage.contains("cacheonly")) {
            return "cache_only";
        }
        if (stage.contains("rescue_merge") || stage.contains("rescuemerge")) {
            return "rescue_merge";
        }
        if (stage.contains("vector_fallback") || stage.contains("vectorfallback")) {
            return "vector_fallback";
        }
        if (stage.contains("strict_filter_starvation")) {
            return "strict_filter_starvation";
        }
        if (stage.contains("official_only") || stage.contains("officialonly")) {
            return "official_only";
        }
        if (stage.contains("norescue") || stage.contains("no_rescue")) {
            return "no_rescue";
        }
        return "unknown";
    }

    private static long positiveLong(Object value) {
        long out = 0L;
        if (value instanceof Number n) {
            out = n.longValue();
        } else if (value instanceof String s) {
            try {
                out = Long.parseLong(s.trim());
            } catch (NumberFormatException ignored) {
                FailurePatternTrace.traceSkipped("failurePattern.positiveLong", ignored);
                out = 0L;
            }
        }
        return Math.max(0L, out);
    }

    private CooldownDecision cooldownDecision(FailurePatternKind kind, String source, long tsEpochMillis) {
        String src = canonicalSource(source);
        if (kind == null) {
            recordMeta(src, null, tsEpochMillis, 0, null, 0, false);
            return new CooldownDecision(0, null, 0, false);
        }

        long cooldownMs = cooldownMsFor(kind, src);
        String policy = POLICY_DEFAULT;
        int strikes = 0;
        boolean escalated = false;

        if (kind == FailurePatternKind.CIRCUIT_OPEN) {
            if ("llm".equals(src) || "disambig".equals(src)) {
                policy = POLICY_LLM_SHORT;
                cooldownMs = Duration.ofSeconds(props.getFeedback().getLlmCircuitOpenCooldownSeconds()).toMillis();

                if (props.getFeedback().isLlmCircuitOpenAdaptiveEnabled()) {
                    CircuitOpenAdaptive st = circuitOpenAdaptiveBySource.computeIfAbsent(src, k -> new CircuitOpenAdaptive());
                    synchronized (st) {
                        st.record(tsEpochMillis,
                                props.getFeedback().getLlmCircuitOpenAdaptiveWindowSeconds(),
                                props.getFeedback().getLlmCircuitOpenAdaptiveStrikeThreshold());
                        strikes = st.strikes;
                        if (st.strikes >= Math.max(2, props.getFeedback().getLlmCircuitOpenAdaptiveStrikeThreshold())) {
                            escalated = true;
                        }
                    }

                    if (escalated) {
                        cooldownMs = Duration.ofSeconds(props.getFeedback().getCircuitOpenCooldownSeconds()).toMillis();
                        policy = POLICY_LLM_ESCALATED;
                    }
                }
            }
        }

        recordMeta(src, kind, tsEpochMillis, cooldownMs, policy, strikes, escalated);
        return new CooldownDecision(cooldownMs, policy, strikes, escalated);
    }

    private void recordMeta(String src,
                            FailurePatternKind kind,
                            long tsEpochMillis,
                            long cooldownMs,
                            String policy,
                            int circuitOpenStrikes,
                            boolean circuitOpenEscalated) {
        if (src == null || src.isBlank()) {
            return;
        }
        CooldownMeta meta = cooldownMetaBySource.computeIfAbsent(src, k -> new CooldownMeta());
        meta.lastEventTsEpochMs = tsEpochMillis;
        meta.lastKind = kind;
        meta.lastCooldownMs = cooldownMs;
        meta.lastCooldownPolicy = policy;
        meta.circuitOpenStrikes = circuitOpenStrikes;
        meta.circuitOpenEscalated = circuitOpenEscalated;
    }

    private long cooldownMsFor(FailurePatternKind kind, String source) {
        if (kind == null) {
            return 0;
        }
        return switch (kind) {
            case NAVER_TRACE_TIMEOUT -> Duration.ofSeconds(props.getFeedback().getNaverTraceTimeoutCooldownSeconds()).toMillis();
            case DISAMBIG_FALLBACK -> Duration.ofSeconds(props.getFeedback().getDisambigFallbackCooldownSeconds()).toMillis();
            case CIRCUIT_OPEN -> {
                String src = canonicalSource(source);
                long defaultMs = Duration.ofSeconds(props.getFeedback().getCircuitOpenCooldownSeconds()).toMillis();
                long llmMs = Duration.ofSeconds(props.getFeedback().getLlmCircuitOpenCooldownSeconds()).toMillis();
                if ("llm".equals(src) || "disambig".equals(src)) {
                    yield llmMs;
                }
                yield defaultMs;
            }
            case SEARCH_ZERO_RESULT, SEARCH_AFTER_FILTER_STARVATION, EVIDENCE_INSUFFICIENT, WEB_STARVATION ->
                    Duration.ofSeconds(props.getFeedback().getCircuitOpenCooldownSeconds()).toMillis();
        };
    }

    private void reloadFromJsonlIfStale(boolean force) {
        if (!props.getJsonl().isReadEnabled()) {
            return;
        }
        try {
            long now = System.currentTimeMillis();
            if (!force && (now - lastReloadMs) < props.getJsonl().getReloadMinIntervalMs()) {
                return;
            }

            Path p = Path.of(props.getJsonl().getPath());
            if (!Files.exists(p)) {
                lastReloadMs = now;
                return;
            }

            // Only reload if file changed.
            long lm = Files.getLastModifiedTime(p).toMillis();
            if (!force && lm <= lastReloadMs) {
                return;
            }

            // Read tail (bounded)
            List<String> lines = new ArrayList<>();
            int maxLines = Math.max(10, props.getJsonl().getReloadMaxLines());
            try (BufferedReader r = Files.newBufferedReader(p)) {
                String line;
                while ((line = r.readLine()) != null) {
                    lines.add(line);
                    if (lines.size() > maxLines) {
                        lines.remove(0);
                    }
                }
            }

            // Rebuild cooldown from tail
            cooldown.clear();
            for (String l : lines) {
                FailurePatternEvent evt = parseJsonl(l);
                if (evt == null || evt.kind() == null) {
                    continue;
                }
                String src = canonicalSource(evt.source());
                long cdMs = evt.cooldownMs() > 0 ? evt.cooldownMs() : cooldownMsFor(evt.kind(), src);
                String policy = evt.cooldownPolicy();
                if (policy == null || policy.isBlank()) {
                    policy = derivePolicy(evt.kind(), src, cdMs);
                }

                recordMeta(src, evt.kind(), evt.tsEpochMillis(), cdMs, policy, 0, POLICY_LLM_ESCALATED.equals(policy));

                if (props.getFeedback().isEnabled()) {
                    cooldown.recordAt(src, evt.tsEpochMillis(), cdMs);
                }
            }

            lastReloadMs = now;
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failurePattern.reloadFromJsonl", ignored);
        }
    }

    private String derivePolicy(FailurePatternKind kind, String src, long cdMs) {
        if (kind == null) {
            return null;
        }
        if (kind == FailurePatternKind.CIRCUIT_OPEN) {
            long llmBase = Duration.ofSeconds(props.getFeedback().getLlmCircuitOpenCooldownSeconds()).toMillis();
            if (("llm".equals(src) || "disambig".equals(src)) && cdMs <= llmBase) {
                return POLICY_LLM_SHORT;
            }
            if (("llm".equals(src) || "disambig".equals(src)) && cdMs > llmBase) {
                return POLICY_LLM_ESCALATED;
            }
            return POLICY_DEFAULT;
        }
        return POLICY_DEFAULT;
    }

    private FailurePatternEvent parseJsonl(String line) {
        if (line == null || line.isBlank()) {
            return null;
        }
        try {
            JsonNode n = om.readTree(line);
            long ts = n.path("tsEpochMillis").asLong(0);
            FailurePatternKind kind = parseKind(n.path("kind").asText(null));
            String source = n.path("source").asText(null);
            String key = n.path("key").asText(null);
            long cooldownMs = n.path("cooldownMs").asLong(0);
            String cooldownPolicy = n.path("cooldownPolicy").asText(null);
            String logger = n.path("logger").asText(null);
            String level = n.path("level").asText(null);
            String msg = n.path("message").asText(null);
            return new FailurePatternEvent(ts, kind, source, key, cooldownMs, cooldownPolicy, logger, level, msg);
        } catch (Exception ignored) {
            FailurePatternTrace.traceSkipped("failurePattern.parseJsonl", ignored);
            return null;
        }
    }

    private static FailurePatternKind parseKind(String s) {
        if (s == null || s.isBlank()) {
            return null;
        }
        try {
            return FailurePatternKind.valueOf(s.trim().toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException ignored) {
            FailurePatternTrace.traceSkipped("failurePattern.parseKind", ignored);
            return null;
        }
    }

    private static String canonicalSource(String source) {
        String s = safeLower(source);
        if (s.contains("disambig")) {
            return "disambig";
        }
        if (s.contains("query-transformer") || s.contains("transformer")) {
            return "qtx";
        }
        if (s.contains("llm") || s.contains("chat") || s.contains("model") || s.contains("completion")) {
            return "llm";
        }
        if (s.contains("naver") || s.contains("brave") || s.contains("serpapi")
                || s.contains("serp_api") || s.contains("tavily") || s.contains("web")) {
            return "web";
        }
        return s;
    }

    private static String inferSourceFromKey(String keyLower) {
        if (keyLower == null) {
            return "web";
        }
        String k = keyLower;
        if (k.contains("vector") || k.contains("rag")) {
            return "vector";
        }
        if (k.contains("kg") || k.contains("graph")) {
            return "kg";
        }
        if (k.contains("disambig")) {
            return "disambig";
        }

        // QueryTransformer: separate cooldown group to avoid cross-stage contagion.
        if (k.contains("query-transformer") || k.contains("query_transformer") || k.contains("querytransformer")
                || (k.contains("query") && k.contains("transformer"))) {
            return "qtx";
        }

        // LLM/Chat related keys
        if (k.contains("llm") || k.contains("chat") || k.contains("draft")
                || k.contains("completion") || k.contains("model")) {
            return "llm";
        }

        return "web";
    }

    private static String safeLower(String s) {
        if (s == null) {
            return "unknown";
        }
        String t = s.trim();
        if (t.isEmpty()) {
            return "unknown";
        }
        return t.toLowerCase(Locale.ROOT);
    }

    private static final class CircuitOpenAdaptive {
        long lastTsEpochMs;
        int strikes;

        void record(long tsEpochMs, long windowSeconds, int strikeThreshold) {
            long windowMs = Duration.ofSeconds(Math.max(1, windowSeconds)).toMillis();
            int th = Math.max(2, strikeThreshold);

            if (lastTsEpochMs <= 0 || (tsEpochMs - lastTsEpochMs) > windowMs) {
                strikes = 1;
            } else {
                strikes++;
            }
            lastTsEpochMs = tsEpochMs;

            // clamp to avoid unbounded growth
            if (strikes > (th * 4)) {
                strikes = th * 4;
            }
        }
    }

    private static final class CooldownMeta {
        volatile long lastEventTsEpochMs;
        volatile FailurePatternKind lastKind;
        volatile long lastCooldownMs;
        volatile String lastCooldownPolicy;
        volatile int circuitOpenStrikes;
        volatile boolean circuitOpenEscalated;
    }

    private static final class CooldownDecision {
        final long cooldownMs;
        final String cooldownPolicy;
        final int strikes;
        final boolean escalated;

        CooldownDecision(long cooldownMs, String cooldownPolicy, int strikes, boolean escalated) {
            this.cooldownMs = cooldownMs;
            this.cooldownPolicy = cooldownPolicy;
            this.strikes = strikes;
            this.escalated = escalated;
        }
    }

    /**
     * Lightweight view for request-scoped diagnostics.
     */
    public record CooldownView(
            String source,
            boolean coolingDown,
            long remainingMs,
            long lastCooldownMs,
            String lastCooldownPolicy,
            String lastKind,
            int circuitOpenStrikes,
            boolean circuitOpenEscalated
    ) {
    }
}
