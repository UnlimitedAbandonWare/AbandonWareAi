package com.example.lms.search.policy;

import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.trace.SafeRedactor;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Provider-safe query variant planner.
 *
 * <p>No network, no LLM, and no raw query logging. Providers use the returned
 * counts/reason for redacted telemetry only.
 */
public final class AdaptiveSearchQueryVariants {

    private static final String DISABLED = "disabled";
    private static final Pattern FENCE_OR_WHITESPACE = Pattern.compile(
            "(?s:(```.*?(?:```|\\z)|~~~.*?(?:~~~|\\z)))|[\\p{Cntrl}\\s]+");

    public enum Provider {
        NAVER,
        BRAVE
    }

    public record Options(
            Provider provider,
            boolean enabled,
            int maxQueries,
            long remainingBudgetMs,
            long maxOverallTimeoutMs,
            long perCallFloorMs,
            boolean recallMode,
            boolean providerEmpty,
            boolean afterFilterStarved) {
    }

    public record Plan(
            List<String> queries,
            String triggerReason,
            int sliceCount,
            int expansionCount,
            long budgetMs,
            long perCallMs,
            boolean enabled,
            double validationTemperature,
            double explorationTemperature,
            double explorationRate,
            String temperatureProfile) {

        public List<String> variants() {
            if (queries == null || queries.size() <= 1) {
                return List.of();
            }
            return List.copyOf(queries.subList(1, queries.size()));
        }

        public Diagnostics diagnostics() {
            return Diagnostics.from(queries);
        }

        public List<VariantLaneDiagnostic> variantLaneDiagnostics() {
            List<String> safeQueries = queries == null ? List.of() : queries.stream()
                    .map(AdaptiveSearchQueryVariants::compact)
                    .filter(value -> !value.isBlank())
                    .toList();
            if (safeQueries.size() <= 1) {
                return List.of();
            }
            List<VariantLaneDiagnostic> out = new ArrayList<>();
            for (int i = 1; i < safeQueries.size(); i++) {
                String query = safeQueries.get(i);
                String laneLabel = Diagnostics.laneLabel(query);
                String role = laneRole(laneLabel);
                double temperature = "exploration".equals(role) ? explorationTemperature : validationTemperature;
                out.add(new VariantLaneDiagnostic(
                        i,
                        i - 1,
                        laneLabel,
                        role,
                        temperature,
                        SafeRedactor.hash12(query)));
            }
            return List.copyOf(out);
        }

        public List<String> variantLaneTemperatureHints() {
            return variantLaneDiagnostics().stream()
                    .map(VariantLaneDiagnostic::temperatureHint)
                    .toList();
        }
    }

    public record VariantLaneDiagnostic(
            int queryIndex,
            int variantIndex,
            String laneLabel,
            String role,
            double temperature,
            String queryHash12) {

        public String temperatureHint() {
            return variantIndex + ":" + laneLabel + "@" + temperature + "#" + queryHash12;
        }
    }

    public record Diagnostics(
            int queryCount,
            int variantCount,
            String querySeedHash12,
            String variantSetHash12,
            int verificationLaneCount,
            int explorationLaneCount,
            List<String> laneLabels) {

        public String laneSummary() {
            return laneLabels == null || laneLabels.isEmpty() ? "" : String.join("|", laneLabels);
        }

        private static Diagnostics from(List<String> queries) {
            List<String> safeQueries = queries == null ? List.of() : queries.stream()
                    .map(AdaptiveSearchQueryVariants::compact)
                    .filter(value -> !value.isBlank())
                    .toList();
            List<String> variants = safeQueries.size() <= 1 ? List.of() : safeQueries.subList(1, safeQueries.size());
            List<String> labels = variants.stream()
                    .map(Diagnostics::laneLabel)
                    .toList();
            long verification = labels.stream().filter(label -> label.startsWith("verification:")).count();
            long exploration = labels.stream().filter(label -> label.startsWith("exploration:")).count();
            return new Diagnostics(
                    safeQueries.size(),
                    variants.size(),
                    SafeRedactor.hash12(safeQueries.isEmpty() ? "" : safeQueries.get(0)),
                    SafeRedactor.hash12(String.join("\u001f", variants)),
                    Math.toIntExact(Math.min(Integer.MAX_VALUE, verification)),
                    Math.toIntExact(Math.min(Integer.MAX_VALUE, exploration)),
                    List.copyOf(labels));
        }

        private static String laneLabel(String query) {
            String q = key(query);
            if (q.endsWith(GrokPromotionDiscovery.DISCOVERY_SUFFIX)) {
                return "exploration:account_promotion";
            }
            if (q.endsWith(GrokPromotionDiscovery.VERIFICATION_SUFFIX)) {
                return "verification:promotion_terms";
            }
            if (q.endsWith(" 비교") || q.endsWith(" comparison")) {
                return "verification:comparison_entities";
            }
            if (q.endsWith(" implementation examples")) {
                return "verification:implementation_examples";
            }
            if (q.endsWith(" official source")) {
                return "verification:official_source";
            }
            if (q.endsWith(" latest update")) {
                return "exploration:latest_update";
            }
            if (q.endsWith(" counterexample")) {
                return "exploration:counterexample";
            }
            if (q.endsWith(" failure modes")) {
                return "exploration:failure_modes";
            }
            if (q.endsWith(" changelog")) {
                return "exploration:changelog";
            }
            if (q.endsWith(" reference docs")) {
                return "exploration:reference_docs";
            }
            if (q.endsWith(" docs") || q.endsWith(" documentation") || q.endsWith(" release notes")
                    || q.endsWith(" spec")) {
                return "verification:authority_reference";
            }
            if (q.endsWith(" guide") || q.endsWith(" usage examples") || q.endsWith(" tutorial")
                    || q.endsWith(" examples")) {
                return "exploration:examples";
            }
            return "other:derived";
        }
    }

    private AdaptiveSearchQueryVariants() {
    }

    public static Plan plan(String originalQuery, List<String> baseCandidates, Options options) {
        Options o = options == null
                ? new Options(Provider.NAVER, false, 1, 0L, 0L, 0L, false, false, false)
                : options;
        int providerCap = o.provider() == Provider.BRAVE ? 3 : 9;
        int maxQueries = clamp(o.maxQueries(), 1, providerCap);
        long maxOverall = Math.max(0L, o.maxOverallTimeoutMs());
        long remaining = o.remainingBudgetMs() > 0 ? o.remainingBudgetMs() : maxOverall;
        long budgetMs = maxOverall > 0 ? Math.min(remaining, maxOverall) : Math.max(0L, remaining);
        long floorMs = Math.max(1L, o.perCallFloorMs());

        int queryLimit = o.enabled()
                ? (int) Math.min(maxQueries, Math.max(1L, budgetMs / floorMs))
                : Integer.MAX_VALUE;

        String original = compact(originalQuery);
        QueryIntentSignals.IntentSignalResult intentSignals = analyzeIntentSignals(original);
        boolean comparisonIntent = intentSignals != null && intentSignals.comparisonDetected();
        boolean recencyIntent = intentSignals != null && intentSignals.hasRecencyCue();
        boolean conditionalIntent = intentSignals != null
                && intentSignals.conditionQualifier() != null
                && !intentSignals.conditionQualifier().isBlank();
        boolean negatedComparison = intentSignals != null
                && intentSignals.hasNegationOrException()
                && !intentSignals.comparisonDetected()
                && mentionsComparison(original);
        boolean specialOnlyInput = intentSignals != null
                && intentSignals.hasSpecialInput()
                && !comparisonIntent
                && !recencyIntent
                && !conditionalIntent;
        boolean recoveryRequested = o.providerEmpty() || o.afterFilterStarved() || o.recallMode();
        boolean promotionDiscovery = GrokPromotionDiscovery.matches(original);
        LinkedHashMap<String, String> out = new LinkedHashMap<>();
        if (o.enabled() && (promotionDiscovery || comparisonIntent || recencyIntent || conditionalIntent
                || negatedComparison || specialOnlyInput)) {
            // Keep plan/platform/account constraints even when rewrites fill the cap.
            add(out, original);
        }
        addAll(out, baseCandidates, queryLimit);
        if (out.size() < queryLimit) {
            add(out, original);
        }

        if (out.isEmpty()) {
            return plan(List.of(), "blank", 0, 0, budgetMs, floorMs, false, SearchPolicyMode.OFF);
        }
        if (!o.enabled()) {
            return plan(List.copyOf(out.values()), DISABLED, 0, 0, budgetMs, floorMs, false, SearchPolicyMode.OFF);
        }
        if (queryLimit == 1) {
            long perCallMs = budgetMs > 0 ? Math.min(floorMs, budgetMs) : floorMs;
            return plan(capped(out, queryLimit), "budget", 0, 0, budgetMs, perCallMs, true, SearchPolicyMode.PRECISION);
        }
        if (specialOnlyInput && !recoveryRequested) {
            List<String> queries = capped(out, queryLimit);
            return plan(queries, "special-input", 0, 0, budgetMs,
                    boundedPerCallMs(budgetMs, floorMs, queries.size()), true, SearchPolicyMode.PRECISION);
        }
        if (negatedComparison && !recoveryRequested) {
            List<String> queries = capped(out, queryLimit);
            return plan(queries, "negated-comparison", 0, 0, budgetMs,
                    boundedPerCallMs(budgetMs, floorMs, queries.size()), true, SearchPolicyMode.PRECISION);
        }

        if (promotionDiscovery) {
            // A successful list-price result is not exhaustive account-offer evidence.
            // Reserve bounded discovery and verification slots before generic slices.
            LinkedHashMap<String, String> promotion = new LinkedHashMap<>();
            add(promotion, original);
            add(promotion, original + GrokPromotionDiscovery.DISCOVERY_SUFFIX);
            if (queryLimit >= 3) {
                add(promotion, original + GrokPromotionDiscovery.VERIFICATION_SUFFIX);
            }
            List<String> queries = capped(promotion, queryLimit);
            String reason = "promotion-discovery:" + triggerReason(o, false);
            return plan(queries, reason, 0, queries.size() - 1, budgetMs,
                    budgetMs / queries.size(), true, SearchPolicyMode.BALANCED);
        }

        List<String> slices = QuerySlicer.slice(original, 2, 1, Math.max(1, queryLimit - out.size()));
        boolean structuralCompound = isCompound(original, slices);
        boolean signalCompound = intentSignals != null && intentSignals.compound();
        boolean compound = structuralCompound || signalCompound;
        String trigger = triggerReason(o, compound);
        SearchPolicyMode mode;
        if (specialOnlyInput) {
            mode = SearchPolicyMode.PRECISION;
        } else if (recoveryRequested) {
            mode = SearchPolicyMode.RECALL;
        } else if (comparisonIntent) {
            mode = SearchPolicyMode.DISAMBIGUATE;
        } else if (recencyIntent) {
            mode = SearchPolicyMode.RECALL;
        } else {
            mode = SearchPolicyMode.BALANCED;
        }
        if (!recoveryRequested) {
            if (comparisonIntent) {
                trigger = conditionalIntent ? "comparative-conditional-query" : "comparative-query";
            } else if (recencyIntent) {
                trigger = "recency-query";
            } else if (conditionalIntent) {
                trigger = "conditional-query";
            }
        }
        boolean intentDriven = comparisonIntent || recencyIntent || conditionalIntent;
        boolean broadExpansion = recoveryRequested || structuralCompound || (signalCompound && !comparisonIntent);
        if ("base-only".equals(trigger) && !intentDriven) {
            return plan(capped(out, queryLimit), trigger, 0, 0, budgetMs, floorMs, true, SearchPolicyMode.BALANCED);
        }

        int expansionCount = 0;
        int beforeReservedLanes = out.size();
        if (intentDriven && out.size() < queryLimit) {
            for (String laneVariant : intentAwareLaneVariants(original, intentSignals, mode)) {
                add(out, laneVariant);
                if (out.size() >= queryLimit) {
                    break;
                }
            }
        }
        if (broadExpansion && out.size() < queryLimit) {
            for (String laneVariant : deterministicLaneVariants(original, mode)) {
                add(out, laneVariant);
                if (out.size() >= queryLimit) {
                    break;
                }
            }
        }
        expansionCount += Math.max(0, out.size() - beforeReservedLanes);

        int beforeSlices = out.size();
        for (String slice : slices) {
            if (out.size() >= queryLimit) {
                break;
            }
            addLooselyDistinct(out, slice);
        }
        int sliceCount = Math.max(0, out.size() - beforeSlices);

        if (broadExpansion && out.size() < queryLimit) {
            int beforeMoreExpansions = out.size();
            if (mode != SearchPolicyMode.RECALL) {
                for (String laneVariant : deterministicLaneVariants(original, mode)) {
                    add(out, laneVariant);
                    if (out.size() >= queryLimit) {
                        break;
                    }
                }
            }
            List<String> expansions = StochasticExpander.expand(original, mode, queryLimit - out.size());
            for (String expansion : expansions) {
                addLooselyDistinct(out, expansion);
                if (out.size() >= queryLimit) {
                    break;
                }
            }
            expansionCount += Math.max(0, out.size() - beforeMoreExpansions);
        }
        List<String> queries = capped(out, queryLimit);
        long perCallMs = boundedPerCallMs(budgetMs, floorMs, queries.size());
        return plan(queries, trigger, sliceCount, expansionCount, budgetMs, perCallMs, true, mode);
    }

    private static long boundedPerCallMs(long budgetMs, long floorMs, int queryCount) {
        return Math.max(floorMs, budgetMs / Math.max(1, queryCount));
    }

    private static QueryIntentSignals.IntentSignalResult analyzeIntentSignals(String query) {
        if (query == null || query.isBlank()) {
            return null;
        }
        try {
            return QueryIntentSignals.analyze(query);
        } catch (RuntimeException ignored) {
            return null;
        }
    }

    private static List<String> intentAwareLaneVariants(
            String query,
            QueryIntentSignals.IntentSignalResult signals,
            SearchPolicyMode mode) {
        if (signals == null || mode == SearchPolicyMode.OFF) {
            return List.of();
        }
        String base = queryStem(query);
        if (base.isBlank()) {
            return List.of();
        }
        LinkedHashMap<String, String> out = new LinkedHashMap<>();
        String condition = compact(signals.conditionQualifier());
        if (signals.comparisonDetected()) {
            List<String> entities = signals.entities().stream()
                    .map(AdaptiveSearchQueryVariants::compact)
                    .filter(entity -> !entity.isBlank())
                    .distinct()
                    .toList();
            if (entities.size() >= 2) {
                String pair = String.join(" ", entities);
                String axis = signals.comparisonAxes().stream()
                        .map(AdaptiveSearchQueryVariants::compact)
                        .filter(value -> !value.isBlank())
                        .findFirst()
                        .orElse("");
                String core = pair + (axis.isBlank() ? "" : " " + axis);
                String comparisonSuffix = containsHangul(core) ? " 비교" : " comparison";
                add(out, withCondition(core + comparisonSuffix, condition));
                add(out, withCondition(core + " official source", condition));
            } else {
                add(out, withCondition(base + " official source", condition));
            }
        }
        if (signals.hasRecencyCue()) {
            add(out, withCondition(base + " changelog", condition));
            add(out, withCondition(base + " latest update", condition));
        } else if (!signals.comparisonDetected() && !condition.isBlank()) {
            add(out, withCondition(base + " official source", condition));
        }
        return List.copyOf(out.values());
    }

    private static String withCondition(String query, String condition) {
        String q = compact(query);
        String c = compact(condition);
        if (q.isBlank() || c.isBlank() || key(q).contains(key(c))) {
            return q;
        }
        return containsHangul(c) ? c + " " + q : q + " " + c;
    }

    private static String queryStem(String query) {
        return compact(query).replaceAll("[\\s.!?。！？]+$", "");
    }

    private static boolean containsHangul(String value) {
        String safe = compact(value);
        return safe.codePoints().anyMatch(cp -> cp >= 0xAC00 && cp <= 0xD7A3);
    }

    private static boolean mentionsComparison(String query) {
        String q = key(query);
        return q.contains("비교")
                || q.contains("차이")
                || q.contains("compare")
                || q.contains("comparing")
                || q.contains("comparison")
                || q.contains("versus")
                || q.contains("difference")
                || q.matches(".*(?:^|\\s)vs\\.?(?:\\s|$).*");
    }

    private static List<String> deterministicLaneVariants(String query, SearchPolicyMode mode) {
        String q = compact(query);
        if (q.isBlank() || mode == SearchPolicyMode.OFF) {
            return List.of();
        }
        List<String> conservative = List.of(
                q + " official source",
                q + " latest update",
                q + " counterexample");
        if (mode != SearchPolicyMode.RECALL) {
            return conservative;
        }
        List<String> exploration = seedRotatedRecallExplorationLanes(q);
        List<String> recall = new ArrayList<>(2 + exploration.size());
        recall.add(q + " official source");
        if (!exploration.isEmpty()) {
            recall.add(exploration.get(0));
        }
        recall.add(q + " implementation examples");
        for (int i = 1; i < exploration.size(); i++) {
            recall.add(exploration.get(i));
        }
        return List.copyOf(recall);
    }

    private static List<String> seedRotatedRecallExplorationLanes(String query) {
        List<String> lanes = List.of(
                query + " latest update",
                query + " counterexample",
                query + " failure modes",
                query + " changelog",
                query + " reference docs");
        if (lanes.size() <= 1) {
            return lanes;
        }
        int offset = Math.floorMod(("RECALL|" + key(query)).hashCode(), lanes.size());
        List<String> rotated = new ArrayList<>(lanes.size());
        for (int i = 0; i < lanes.size(); i++) {
            rotated.add(lanes.get((offset + i) % lanes.size()));
        }
        if (hasRecencyOrChangelogIntent(query)) {
            return pinFirst(rotated, query + " changelog");
        }
        return List.copyOf(rotated);
    }

    private static boolean hasRecencyOrChangelogIntent(String query) {
        String q = key(query);
        if (q.isBlank()) {
            return false;
        }
        return containsAny(q,
                "changelog",
                "change log",
                "release note",
                "release notes",
                "latest",
                "current",
                "today",
                "recent",
                "현재",
                "오늘",
                "요즘",
                "최신",
                "최근",
                "업데이트",
                "변경",
                "릴리즈")
                || q.matches(".*(?:^|\\D)20\\d{2}(?:\\D|$).*");
    }

    private static List<String> pinFirst(List<String> values, String preferred) {
        String preferredKey = key(preferred);
        if (preferredKey.isBlank()) {
            return List.copyOf(values);
        }
        List<String> out = new ArrayList<>(values.size());
        for (String value : values) {
            if (preferredKey.equals(key(value))) {
                out.add(value);
                break;
            }
        }
        if (out.isEmpty()) {
            return List.copyOf(values);
        }
        for (String value : values) {
            if (!preferredKey.equals(key(value))) {
                out.add(value);
            }
        }
        return List.copyOf(out);
    }

    private static boolean containsAny(String value, String... needles) {
        for (String needle : needles) {
            if (value.contains(needle)) {
                return true;
            }
        }
        return false;
    }

    private static Plan plan(List<String> queries,
                             String triggerReason,
                             int sliceCount,
                             int expansionCount,
                             long budgetMs,
                             long perCallMs,
                             boolean enabled,
                             SearchPolicyMode mode) {
        RewriteTemperatureProfile profile = rewriteTemperatureProfile(mode, enabled);
        return new Plan(
                queries,
                triggerReason,
                sliceCount,
                expansionCount,
                budgetMs,
                perCallMs,
                enabled,
                profile.validationTemperature(),
                profile.explorationTemperature(),
                profile.explorationRate(),
                profile.label());
    }

    private record RewriteTemperatureProfile(
            String label,
            double validationTemperature,
            double explorationTemperature,
            double explorationRate) {
    }

    private static RewriteTemperatureProfile rewriteTemperatureProfile(SearchPolicyMode mode, boolean enabled) {
        if (!enabled || mode == null || mode == SearchPolicyMode.OFF) {
            return new RewriteTemperatureProfile(DISABLED, 0.0d, 0.0d, 0.0d);
        }
        return switch (mode) {
            case PRECISION -> new RewriteTemperatureProfile("conservative", 0.12d, 0.22d, 0.08d);
            case BALANCED -> new RewriteTemperatureProfile("balanced", 0.18d, 0.42d, 0.18d);
            case RECALL -> new RewriteTemperatureProfile("exploratory", 0.22d, 0.68d, 0.30d);
            case DISAMBIGUATE -> new RewriteTemperatureProfile("disambiguate", 0.16d, 0.38d, 0.14d);
            case OFF -> new RewriteTemperatureProfile(DISABLED, 0.0d, 0.0d, 0.0d);
        };
    }

    private static String triggerReason(Options o, boolean compound) {
        if (o.afterFilterStarved()) {
            return "after-filter-starvation";
        }
        if (o.providerEmpty()) {
            return "provider-empty";
        }
        if (o.recallMode()) {
            return "recall-policy";
        }
        if (compound) {
            return "compound-query";
        }
        return "base-only";
    }

    private static boolean isCompound(String query, List<String> slices) {
        String q = compact(query);
        if (!slices.isEmpty()) {
            return true;
        }
        if (q.length() >= 96) {
            return true;
        }
        String[] tokens = q.isBlank() ? new String[0] : q.split("\\s+");
        return tokens.length >= 13;
    }

    private static void addAll(LinkedHashMap<String, String> out, List<String> candidates, int queryLimit) {
        if (candidates == null) {
            return;
        }
        for (String candidate : candidates) {
            if (out.size() >= queryLimit) {
                break;
            }
            add(out, candidate);
        }
    }

    private static void add(LinkedHashMap<String, String> out, String candidate) {
        String s = compact(candidate);
        if (s.isBlank()) {
            return;
        }
        String key = key(s);
        if (!key.isBlank()) {
            out.putIfAbsent(key, s);
        }
    }

    private static void addLooselyDistinct(LinkedHashMap<String, String> out, String candidate) {
        String s = compact(candidate);
        if (s.isBlank()) {
            return;
        }
        Set<String> candidateTokens = tokenSet(s);
        for (String existing : out.values()) {
            if (jaccard(candidateTokens, tokenSet(existing)) >= 0.94d) {
                return;
            }
        }
        add(out, s);
    }

    private static List<String> capped(LinkedHashMap<String, String> out, int maxQueries) {
        List<String> values = new ArrayList<>(out.values());
        if (values.size() <= maxQueries) {
            return List.copyOf(values);
        }
        return List.copyOf(values.subList(0, maxQueries));
    }

    private static String compact(String value) {
        String input = Objects.toString(value, "");
        return FENCE_OR_WHITESPACE.matcher(input).replaceAll(match -> {
            String fence = match.group(1);
            if (fence != null) {
                return Matcher.quoteReplacement(fence);
            }
            return match.start() == 0 || match.end() == input.length() ? "" : " ";
        });
    }

    private static String key(String value) {
        return compact(value).toLowerCase(Locale.ROOT);
    }

    private static String laneRole(String laneLabel) {
        String safe = SafeRedactor.traceLabelOrFallback(laneLabel, "other");
        int colon = safe.indexOf(':');
        return colon > 0 ? safe.substring(0, colon) : safe;
    }

    private static Set<String> tokenSet(String value) {
        String compact = key(value);
        if (compact.isBlank()) {
            return Set.of();
        }
        return new java.util.LinkedHashSet<>(List.of(compact.split("\\s+")));
    }

    private static double jaccard(Set<String> a, Set<String> b) {
        if (a.isEmpty() || b.isEmpty()) {
            return 0.0d;
        }
        int intersection = 0;
        for (String token : a) {
            if (b.contains(token)) {
                intersection++;
            }
        }
        int union = a.size() + b.size() - intersection;
        return union <= 0 ? 0.0d : (double) intersection / (double) union;
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }
}
