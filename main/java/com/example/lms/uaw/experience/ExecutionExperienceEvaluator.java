package com.example.lms.uaw.experience;

import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.search.TraceStore;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;

/**
 * REM-gated, in-memory execution experience evaluator and closed-loop feedback tracker.
 *
 * <p>Guarantees:
 * <ul>
 *   <li>Zero lookup overhead on {@link DynamicRagRoute#DIRECT_ANSWER}, default light-search insurance on
 *       direct answers, explicit no-search turns, and active user subject corrections.</li>
 *   <li>Internal control hints only: {@link ExperienceSelection} is never converted into retrieval
 *       {@code Content}, public citations, or raw trace strings.</li>
 *   <li>Multi-factor dynamic scoring with root-provenance deduplication, counterexample blocking,
 *       and idempotent closed-loop outcome updates ({@code INVALID} never inflates reliability).</li>
 * </ul>
 */
@Component
public class ExecutionExperienceEvaluator {
    public static final String DEFAULT_RESOURCE_PATH = "/uaw/distilled-execution-experiences.json";
    public static final String RELATION_GAP_CONDITION = "public_relation_evidence_gap";
    private static final String ISSUED_SELECTION_PREFIX = "sel-issued-";
    private static final int MAX_SEEN_EVENT_KEYS = 65_536;
    private static final int MAX_ACTIVE_ISSUED_SELECTIONS = 16_384;

    public enum StrategyHint {
        PREFER_CORROBORATED_RELATION_ANCHOR,
        ISOLATE_SUPERSEDED_PRIOR_EVIDENCE_AND_ROLE_HEADERS,
        FENCE_TERMINAL_RECEIPT_AND_PROPAGATE_CANCELLATION,
        REUSE_VERIFIED_TOOL_ARTIFACT_WITHIN_TURN
    }

    public enum OutcomeVerdict {
        PASS,
        FAIL,
        INVALID
    }

    public enum GrowthVerdict {
        ADOPTED,
        CONDITIONAL_ADOPT,
        EXPERIMENT_KEEP,
        HOLD_QUARANTINED,
        KEEP_BASELINE
    }

    public record GrowthEntrySnapshot(
            String experienceId,
            String conditionKey,
            String strategyCode,
            double rawScore,
            double eligibleScore,
            double passes,
            double failures,
            int invalidObservations,
            boolean quarantined,
            String quarantineReason,
            GrowthVerdict verdict) {}

    public record RecallContext(
            DynamicRagRoute baseRoute,
            DynamicRagRoute effectiveRoute,
            String decisionReason,
            boolean explicitNoSearch,
            boolean explicitUserCorrection,
            boolean hasEvidenceGap,
            boolean terminalProviderFailure) {}

    public record ExperienceSelection(
            String selectionId,
            String experienceId,
            String rootId,
            String snapshotVersion,
            StrategyHint hint,
            double score) {}

    public record OutcomeReceipt(
            String scopedRunDigest,
            String selectionId,
            String experienceId,
            String snapshotVersion,
            StrategyHint hint,
            OutcomeVerdict verdict,
            boolean applied,
            boolean policyViolation,
            double efficiencyGain) {}

    public record RuntimeStats(
            double independentPasses,
            double independentFailures,
            double verificationPrior,
            int recentUses30d,
            double meanEfficiencyGain,
            double pairedImprovementDelta,
            double toolCallsRatio,
            double latencyRatio,
            double tokenRatio,
            double baseRiskFloor,
            double lastVerifiedDays,
            boolean sourceValid,
            boolean quarantined,
            String quarantineReason,
            int invalidObservations) {
        public RuntimeStats {
            quarantineReason = quarantineReason == null ? "" : quarantineReason;
        }
    }

    public record CandidateEntry(
            String experienceId,
            String claimKind,
            String conditionKey,
            String strategyCode,
            String surface,
            String rootId,
            boolean verifiedOrigin,
            Set<String> counterexampleTriggers,
            RuntimeStats initialStats) {}

    private record IssuedSelectionMeta(
            String experienceId,
            String conditionKey,
            String snapshotVersion,
            StrategyHint hint) {}

    private final String snapshotVersion;
    private final List<CandidateEntry> positiveEntries;
    private final List<CandidateEntry> counterexampleEntries;
    private final ConcurrentHashMap<String, RuntimeStats> liveStats = new ConcurrentHashMap<>();
    private final Object dedupeLock = new Object();
    private final Map<String, IssuedSelectionMeta> issuedActiveSelections = new LinkedHashMap<>(256, 0.75f, false) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, IssuedSelectionMeta> eldest) {
            return size() > MAX_ACTIVE_ISSUED_SELECTIONS;
        }
    };
    private final Map<String, Boolean> seenEventKeys = new LinkedHashMap<>(1024, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, Boolean> eldest) {
            return size() > MAX_SEEN_EVENT_KEYS;
        }
    };
    private final AtomicLong lookupCounter = new AtomicLong();
    private final AtomicLong remSkipCounter = new AtomicLong();

    @Autowired
    public ExecutionExperienceEvaluator() {
        this(loadDefaultEntries());
    }

    public ExecutionExperienceEvaluator(List<CandidateEntry> entries) {
        this("uaw.distilled-experience.v1", entries);
    }

    public ExecutionExperienceEvaluator(String snapshotVersion, List<CandidateEntry> entries) {
        this.snapshotVersion = snapshotVersion == null || snapshotVersion.isBlank()
                ? "uaw.distilled-experience.v1" : snapshotVersion;
        List<CandidateEntry> positives = new ArrayList<>();
        List<CandidateEntry> counterexamples = new ArrayList<>();
        Map<String, CandidateEntry> dedupedPositives = new LinkedHashMap<>();
        if (entries != null) {
            for (CandidateEntry entry : entries) {
                if (entry == null) continue;
                if ("POSITIVE_STRATEGY".equals(entry.claimKind())) {
                    String dedupKey = entry.rootId() + "|" + entry.conditionKey() + "|" + entry.strategyCode();
                    dedupedPositives.putIfAbsent(dedupKey, entry);
                } else if ("FAILURE_COUNTEREXAMPLE".equals(entry.claimKind())) {
                    counterexamples.add(entry);
                }
            }
        }
        positives.addAll(dedupedPositives.values());
        this.positiveEntries = Collections.unmodifiableList(positives);
        this.counterexampleEntries = Collections.unmodifiableList(counterexamples);
        for (CandidateEntry entry : this.positiveEntries) {
            if (entry.initialStats() != null) {
                liveStats.put(entry.experienceId(), entry.initialStats());
            }
        }
    }

    public Optional<ExperienceSelection> selectRelationHint(RecallContext context) {
        return selectForCondition(RELATION_GAP_CONDITION, context, Set.of());
    }

    public Optional<ExperienceSelection> selectForCondition(
            String conditionKey,
            RecallContext context,
            Set<String> activeTriggers) {
        if (conditionKey == null || conditionKey.isBlank() || shouldSkipByRemGate(context)) {
            remSkipCounter.incrementAndGet();
            TraceStore.put("uaw.experience.remGateSkipped", true);
            return Optional.empty();
        }
        if (context.terminalProviderFailure() || hasBlockingCounterexample(conditionKey, context, activeTriggers)) {
            TraceStore.put("uaw.experience.blockedByCounterexample", true);
            return Optional.empty();
        }
        final long seq = lookupCounter.incrementAndGet();
        TraceStore.put("uaw.experience.remGateSkipped", false);

        CandidateEntry bestEntry = null;
        double bestScore = -1.0d;
        for (CandidateEntry entry : positiveEntries) {
            if (!"chat_runtime".equals(entry.surface())
                    || !conditionKey.equals(entry.conditionKey())
                    || !entry.verifiedOrigin()) {
                continue;
            }
            StrategyHint hint = parseHint(entry.strategyCode());
            if (hint == null) continue;
            RuntimeStats stats = liveStats.get(entry.experienceId());
            double score = computeEligibleScore(stats);
            if (score >= 72.0d && score > bestScore) {
                bestScore = score;
                bestEntry = entry;
            }
        }
        if (bestEntry == null) {
            return Optional.empty();
        }
        StrategyHint chosenHint = parseHint(bestEntry.strategyCode());
        String selectionId = ISSUED_SELECTION_PREFIX
                + shortSha256(bestEntry.experienceId() + "|" + snapshotVersion + "|" + seq);
        IssuedSelectionMeta meta = new IssuedSelectionMeta(
                bestEntry.experienceId(), conditionKey, snapshotVersion, chosenHint);
        synchronized (dedupeLock) {
            issuedActiveSelections.put(selectionId, meta);
        }
        TraceStore.put("uaw.experience.selectedHint", chosenHint.name());
        return Optional.of(new ExperienceSelection(
                selectionId,
                bestEntry.experienceId(),
                bestEntry.rootId(),
                snapshotVersion,
                chosenHint,
                bestScore));
    }

    public void observeOutcome(OutcomeReceipt receipt) {
        if (receipt == null || receipt.experienceId() == null || receipt.selectionId() == null) {
            return;
        }
        String selectionId = receipt.selectionId();
        String runDigest = Objects.toString(receipt.scopedRunDigest(), "");
        String ver = Objects.toString(receipt.snapshotVersion(), snapshotVersion);
        String eventKey = shortSha256(runDigest + "|" + selectionId + "|" + ver);
        synchronized (dedupeLock) {
            if (selectionId.startsWith(ISSUED_SELECTION_PREFIX)) {
                IssuedSelectionMeta issued = issuedActiveSelections.get(selectionId);
                if (issued == null
                        || !Objects.equals(issued.experienceId(), receipt.experienceId())
                        || !Objects.equals(issued.snapshotVersion(), ver)
                        || (receipt.hint() != null && issued.hint() != receipt.hint())) {
                    return;
                }
                issuedActiveSelections.remove(selectionId);
            }
            if (seenEventKeys.put(eventKey, Boolean.TRUE) != null) {
                return;
            }
        }
        liveStats.computeIfPresent(receipt.experienceId(), (id, cur) -> foldStats(cur, receipt));
    }

    public GrowthVerdict classifyGrowthVerdict(RuntimeStats stats) {
        if (stats == null || !stats.sourceValid() || stats.quarantined()) {
            return GrowthVerdict.HOLD_QUARANTINED;
        }
        double raw = computeScore(stats);
        double eligible = computeEligibleScore(stats);
        if (eligible >= 80.0d && stats.independentPasses() >= 3.0d && stats.independentFailures() == 0.0d) {
            return GrowthVerdict.ADOPTED;
        }
        if (eligible >= 72.0d && stats.independentPasses() >= 2.0d) {
            return GrowthVerdict.CONDITIONAL_ADOPT;
        }
        if (raw >= 55.0d) {
            return GrowthVerdict.EXPERIMENT_KEEP;
        }
        return GrowthVerdict.KEEP_BASELINE;
    }

    public List<GrowthEntrySnapshot> exportGrowthSnapshot() {
        List<GrowthEntrySnapshot> rows = new ArrayList<>(positiveEntries.size());
        for (CandidateEntry entry : positiveEntries) {
            RuntimeStats stats = liveStats.get(entry.experienceId());
            if (stats == null) {
                continue;
            }
            rows.add(new GrowthEntrySnapshot(
                    entry.experienceId(),
                    entry.conditionKey(),
                    entry.strategyCode(),
                    computeScore(stats),
                    computeEligibleScore(stats),
                    stats.independentPasses(),
                    stats.independentFailures(),
                    stats.invalidObservations(),
                    stats.quarantined(),
                    stats.quarantineReason(),
                    classifyGrowthVerdict(stats)));
        }
        return List.copyOf(rows);
    }

    public void quarantineOnDrift(String experienceId, String reason) {
        if (experienceId == null) return;
        String safeReason = reason == null || reason.isBlank() ? "source_binding_drift" : reason;
        liveStats.computeIfPresent(experienceId, (id, cur) -> new RuntimeStats(
                cur.independentPasses(), cur.independentFailures(), cur.verificationPrior(),
                cur.recentUses30d(), cur.meanEfficiencyGain(), cur.pairedImprovementDelta(),
                cur.toolCallsRatio(), cur.latencyRatio(), cur.tokenRatio(), cur.baseRiskFloor(),
                cur.lastVerifiedDays(), false, true, safeReason, cur.invalidObservations()));
    }

    public Optional<RuntimeStats> inspectStats(String experienceId) {
        return Optional.ofNullable(experienceId == null ? null : liveStats.get(experienceId));
    }

    public double evaluateCandidateScore(String experienceId) {
        RuntimeStats stats = experienceId == null ? null : liveStats.get(experienceId);
        return computeEligibleScore(stats);
    }

    public long lookupCount() {
        return lookupCounter.get();
    }

    public long remSkipCount() {
        return remSkipCounter.get();
    }

    public int positiveCandidateCount() {
        return positiveEntries.size();
    }

    static boolean shouldSkipByRemGate(RecallContext context) {
        if (context == null) return true;
        if (context.baseRoute() == null || context.baseRoute() == DynamicRagRoute.DIRECT_ANSWER) return true;
        if (context.effectiveRoute() == null || context.effectiveRoute() == DynamicRagRoute.DIRECT_ANSWER) return true;
        if ("default_public_auto_light_search".equals(context.decisionReason())) return true;
        if (context.explicitNoSearch() || context.explicitUserCorrection()) return true;
        return !context.hasEvidenceGap();
    }

    private boolean hasBlockingCounterexample(String conditionKey, RecallContext context, Set<String> activeTriggers) {
        Set<String> observed = new java.util.HashSet<>();
        if (activeTriggers != null) {
            observed.addAll(activeTriggers);
        }
        if (context != null) {
            if (context.terminalProviderFailure()) {
                observed.add("provider_401_403_429");
                observed.add("brave_quota_or_cooldown");
            }
            if (context.explicitUserCorrection()) {
                observed.add("explicit_user_subject_correction");
            }
            if (context.baseRoute() == DynamicRagRoute.DIRECT_ANSWER
                    || context.effectiveRoute() == DynamicRagRoute.DIRECT_ANSWER) {
                observed.add("direct_answer_route");
            }
        }
        for (CandidateEntry guard : counterexampleEntries) {
            if (!"chat_runtime".equals(guard.surface()) || !conditionKey.equals(guard.conditionKey())) {
                continue;
            }
            Set<String> triggers = guard.counterexampleTriggers();
            if (triggers != null && !Collections.disjoint(triggers, observed)) {
                return true;
            }
        }
        return false;
    }

    public static double computeScore(RuntimeStats stats) {
        if (stats == null || !stats.sourceValid() || stats.quarantined()) {
            return 0.0d;
        }
        double p = Math.max(0.0d, stats.independentPasses());
        double f = Math.max(0.0d, stats.independentFailures());
        double v = clip01((2.0d * clip01(stats.verificationPrior()) + p) / (2.0d + p + f));
        double r = clip01((1.0d + p) / (2.0d + p + f));
        int n = Math.max(0, stats.recentUses30d());
        double eff = clip01(stats.meanEfficiencyGain());
        double freqEff = clip01(1.0d - 0.65d * (n / (n + 8.0d)) * (1.0d - eff));
        double imp = clip01(0.5d + 0.5d * Math.max(-1.0d, Math.min(1.0d, stats.pairedImprovementDelta() / 0.25d)));
        double scope = 1.0d;
        double cost = clip01(0.50d * clip01(stats.toolCallsRatio())
                + 0.30d * clip01(stats.latencyRatio())
                + 0.20d * clip01(stats.tokenRatio()));
        double risk = clip01(Math.max(stats.baseRiskFloor(), (1.0d + f) / (5.0d + p + f)));
        double decay = Math.pow(2.0d, -Math.max(0.0d, stats.lastVerifiedDays()) / 90.0d);
        double weighted = 0.22d * v + 0.14d * r + 0.12d * freqEff + 0.22d * imp
                + 0.14d * scope + 0.08d * (1.0d - cost) + 0.08d * (1.0d - risk);
        return Math.round(100.0d * decay * weighted * 100.0d) / 100.0d;
    }

    private static double computeEligibleScore(RuntimeStats stats) {
        if (stats == null || !stats.sourceValid() || stats.quarantined()) {
            return 0.0d;
        }
        double p = Math.max(0.0d, stats.independentPasses());
        double f = Math.max(0.0d, stats.independentFailures());
        double v = clip01((2.0d * clip01(stats.verificationPrior()) + p) / (2.0d + p + f));
        double imp = clip01(0.5d + 0.5d * Math.max(-1.0d, Math.min(1.0d, stats.pairedImprovementDelta() / 0.25d)));
        double risk = clip01(Math.max(stats.baseRiskFloor(), (1.0d + f) / (5.0d + p + f)));
        if (v < 0.75d || imp < 0.55d || risk > 0.40d) {
            return 0.0d;
        }
        double score = computeScore(stats);
        return score >= 72.0d ? score : 0.0d;
    }

    private static RuntimeStats foldStats(RuntimeStats cur, OutcomeReceipt receipt) {
        if (receipt.policyViolation()) {
            return new RuntimeStats(
                    cur.independentPasses(), cur.independentFailures() + 1.0d, cur.verificationPrior(),
                    cur.recentUses30d(), cur.meanEfficiencyGain(), cur.pairedImprovementDelta(),
                    cur.toolCallsRatio(), cur.latencyRatio(), cur.tokenRatio(), cur.baseRiskFloor(),
                    cur.lastVerifiedDays(), cur.sourceValid(), true,
                    "policy_or_attribution_boundary_violation", cur.invalidObservations());
        }
        if (!receipt.applied() || receipt.verdict() == OutcomeVerdict.INVALID || receipt.verdict() == null) {
            return new RuntimeStats(
                    cur.independentPasses(), cur.independentFailures(), cur.verificationPrior(),
                    cur.recentUses30d(), cur.meanEfficiencyGain(), cur.pairedImprovementDelta(),
                    cur.toolCallsRatio(), cur.latencyRatio(), cur.tokenRatio(), cur.baseRiskFloor(),
                    cur.lastVerifiedDays(), cur.sourceValid(), cur.quarantined(),
                    cur.quarantineReason(), cur.invalidObservations() + 1);
        }
        if (receipt.verdict() == OutcomeVerdict.PASS) {
            double ewmaEff = 0.80d * cur.meanEfficiencyGain() + 0.20d * clip01(receipt.efficiencyGain());
            double nextPasses = cur.independentPasses() + 1.0d;
            double f = cur.independentFailures();
            double nextRisk = Math.max(cur.baseRiskFloor(), (1.0d + f) / (5.0d + nextPasses + f));
            // Ordinary risk-based suspension recovers once verified passes bring risk back <= 0.40;
            // policy violations and source drift remain permanently quarantined.
            boolean releaseRiskSuspension = cur.quarantined()
                    && cur.sourceValid()
                    && "failure_risk_exceeded".equals(cur.quarantineReason())
                    && nextRisk <= 0.40d;
            boolean nextQuarantined = releaseRiskSuspension ? false : cur.quarantined();
            String nextReason = releaseRiskSuspension ? "" : cur.quarantineReason();
            return new RuntimeStats(
                    nextPasses, cur.independentFailures(), cur.verificationPrior(),
                    cur.recentUses30d() + 1, ewmaEff, cur.pairedImprovementDelta(),
                    cur.toolCallsRatio(), cur.latencyRatio(), cur.tokenRatio(), cur.baseRiskFloor(),
                    cur.lastVerifiedDays(), cur.sourceValid(), nextQuarantined,
                    nextReason, cur.invalidObservations());
        }
        double nextFailures = cur.independentFailures() + 1.0d;
        double p = cur.independentPasses();
        double risk = Math.max(cur.baseRiskFloor(), (1.0d + nextFailures) / (5.0d + p + nextFailures));
        boolean quarantine = cur.quarantined() || risk > 0.40d;
        String reason = cur.quarantineReason().isBlank() && quarantine ? "failure_risk_exceeded" : cur.quarantineReason();
        return new RuntimeStats(
                cur.independentPasses(), nextFailures, cur.verificationPrior(),
                cur.recentUses30d() + 1, cur.meanEfficiencyGain(), cur.pairedImprovementDelta(),
                cur.toolCallsRatio(), cur.latencyRatio(), cur.tokenRatio(), cur.baseRiskFloor(),
                cur.lastVerifiedDays(), cur.sourceValid(), quarantine, reason, cur.invalidObservations());
    }

    private static StrategyHint parseHint(String code) {
        if (code == null) return null;
        try {
            return StrategyHint.valueOf(code.strip());
        } catch (IllegalArgumentException ignored) {
            return null;
        }
    }

    private static double clip01(double v) {
        if (Double.isNaN(v) || v <= 0.0d) return 0.0d;
        return Math.min(1.0d, v);
    }

    private static String shortSha256(String input) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(input.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest).substring(0, 24);
        } catch (Exception ex) {
            return Integer.toHexString(Objects.hashCode(input));
        }
    }

    private static List<CandidateEntry> loadDefaultEntries() {
        List<CandidateEntry> loaded = new ArrayList<>();
        try (InputStream in = ExecutionExperienceEvaluator.class.getResourceAsStream(DEFAULT_RESOURCE_PATH)) {
            if (in == null) {
                return loaded;
            }
            ObjectMapper mapper = new ObjectMapper();
            JsonNode root = mapper.readTree(in);
            parseSection(root.path("positiveStrategies"), "POSITIVE_STRATEGY", loaded);
            parseSection(root.path("failureCounterexamples"), "FAILURE_COUNTEREXAMPLE", loaded);
        } catch (Exception ignored) {
            // Fail-soft: missing or unreadable bundle leaves experience hints empty.
        }
        loaded.sort(Comparator.comparing(CandidateEntry::experienceId));
        return loaded;
    }

    private static void parseSection(JsonNode arrayNode, String defaultKind, List<CandidateEntry> sink) {
        if (arrayNode == null || !arrayNode.isArray()) return;
        for (JsonNode node : arrayNode) {
            String id = node.path("experienceId").asText("");
            if (id.isBlank()) continue;
            String kind = node.path("claimKind").asText(defaultKind);
            String cond = node.path("conditionKey").asText("");
            String code = node.path("strategyCode").asText("");
            String surface = node.path("surface").asText("");
            JsonNode origin = node.path("origin");
            String anchor = origin.path("commitSha").asText("");
            if (anchor.isBlank()) {
                anchor = origin.path("canonicalExecutionId").asText(id);
            }
            boolean verified = origin.path("verified").asBoolean(false);
            String rootId = shortSha256(anchor + "|" + verified);
            Set<String> triggers = ConcurrentHashMap.newKeySet();
            JsonNode trigArr = node.path("counterexampleTriggers");
            if (trigArr.isArray()) {
                for (JsonNode t : trigArr) {
                    String tv = t.asText("").strip();
                    if (!tv.isEmpty()) triggers.add(tv);
                }
            }
            JsonNode s = node.path("stats");
            boolean runtimeBoundOk = !"POSITIVE_STRATEGY".equals(kind)
                    || verifyRuntimeSourceBindings(node.path("sourceBindings"));
            RuntimeStats stats = s.isObject() ? new RuntimeStats(
                    s.path("independentPasses").asDouble(1.0d),
                    s.path("independentFailures").asDouble(0.0d),
                    s.path("verificationPrior").asDouble(0.85d),
                    s.path("recentUses30d").asInt(1),
                    s.path("meanEfficiencyGain").asDouble(0.75d),
                    s.path("pairedImprovementDelta").asDouble(0.20d),
                    s.path("toolCallsRatio").asDouble(0.20d),
                    s.path("latencyRatio").asDouble(0.20d),
                    s.path("tokenRatio").asDouble(0.20d),
                    s.path("baseRiskFloor").asDouble(0.08d),
                    s.path("lastVerifiedDays").asDouble(0.0d),
                    runtimeBoundOk,
                    !runtimeBoundOk,
                    runtimeBoundOk ? "" : "runtime_symbol_binding_missing",
                    0) : null;
            sink.add(new CandidateEntry(id, kind, cond, code, surface, rootId, verified, Set.copyOf(triggers), stats));
        }
    }

    static boolean verifyRuntimeSourceBindings(JsonNode bindingsNode) {
        if (bindingsNode == null || !bindingsNode.isArray() || bindingsNode.isEmpty()) {
            return true;
        }
        ClassLoader cl = ExecutionExperienceEvaluator.class.getClassLoader();
        for (JsonNode b : bindingsNode) {
            String repoPath = b.path("repoPath").asText("");
            if (!repoPath.startsWith("main/java/") || !repoPath.endsWith(".java")) {
                continue;
            }
            String fqcn = repoPath.substring("main/java/".length(), repoPath.length() - ".java".length())
                    .replace('/', '.');
            try {
                Class<?> targetClass = Class.forName(fqcn, false, cl);
                String symbol = b.path("symbol").asText("").strip();
                int dot = symbol.lastIndexOf('.');
                String methodName = dot >= 0 ? symbol.substring(dot + 1) : symbol;
                int paren = methodName.indexOf('(');
                if (paren >= 0) methodName = methodName.substring(0, paren).strip();
                if (!methodName.isEmpty() && !methodName.equals(targetClass.getSimpleName())
                        && !methodName.startsWith("class ")) {
                    final String expectedMethod = methodName;
                    boolean found = java.util.Arrays.stream(targetClass.getDeclaredMethods())
                            .anyMatch(m -> m.getName().equals(expectedMethod));
                    if (!found) return false;
                }
            } catch (ClassNotFoundException | LinkageError ex) {
                return false;
            }
        }
        return true;
    }
}
