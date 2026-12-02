package com.example.lms.agent.search;

import com.example.lms.agent.roster.ProductAgent;
import com.example.lms.gptsearch.decision.SearchVolatilityClassifier;
import com.example.lms.learning.gemini.GeminiGateway;
import com.example.lms.search.SearchQueryConstraints;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.AdaptiveSearchQueryVariants;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Gemini Flash search augmentation helper: constraint-preserving query expansion,
 * canonical URL/title deduplication, cross-source corroboration & conflict checks,
 * freshness/volatility classification, and bounded failure re-exploration.
 *
 * <p>Stateless and fail-soft: preserves Java 17 / LangChain4j 1.0.1 contracts,
 * never logs raw queries or secrets, and never copies requestedModel into actualModel.
 */
@Component
public class GeminiFlashSearchAugmenter {

    private static final Set<String> NON_RETRYABLE_REASONS = Set.of(
            "provider_unauthorized", "provider_not_configured", "quota_exceeded",
            "rate_limited", "http_401", "http_403", "http_429",
            "cancelled", "policy_blocked", "gemini_daily_cap", "gemini_free_only",
            "gemini_grounding_missing", "grounding_restricted"
    );

    private final Environment env;

    @Autowired
    public GeminiFlashSearchAugmenter(Environment env) {
        this.env = env;
    }

    public GeminiFlashSearchAugmenter() {
        this(null);
    }

    public record QueryExpansionResult(
            String query,
            boolean expanded,
            String requestedModel,
            String actualModel,
            String fallbackReason) {
    }

    public record CrossCheckResult(
            List<ProductAgent.Citation> citations,
            int dedupedCount,
            int crossCheckedCount,
            boolean conflictDetected,
            boolean freshnessChecked,
            String freshnessState) {
    }

    public record AugmentationTrace(
            String requestedModel,
            String actualModel,
            String provider,
            String fallbackReason,
            String transitionState,
            boolean queryExpanded,
            int dedupedCount,
            int crossCheckedCount,
            boolean conflictDetected,
            boolean freshnessChecked,
            boolean reexplored) {

        public Map<String, Object> toTraceMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            if (requestedModel != null && !requestedModel.isBlank()) {
                map.put("search.augment.requestedModel", requestedModel);
            }
            if (actualModel != null && !actualModel.isBlank()) {
                map.put("search.augment.actualModel", actualModel);
            }
            if (provider != null && !provider.isBlank()) {
                map.put("search.augment.provider", provider);
            }
            if (fallbackReason != null && !fallbackReason.isBlank()) {
                map.put("search.augment.fallbackReason", fallbackReason);
            }
            if (transitionState != null && !transitionState.isBlank()) {
                map.put("search.augment.transitionState", transitionState);
            }
            map.put("search.augment.queryExpanded", queryExpanded);
            map.put("search.augment.dedupedCount", (long) Math.max(0, dedupedCount));
            map.put("search.augment.crossCheckedCount", (long) Math.max(0, crossCheckedCount));
            map.put("search.augment.freshnessChecked", freshnessChecked);
            map.put("search.augment.reexplored", reexplored);
            return Map.copyOf(map);
        }
    }

    /** Expand query via Gemini Flash when opted-in, falling back to deterministic variant planner. */
    public QueryExpansionResult expandQuery(String query, Duration budget, GeminiGateway gateway) {
        String safe = query == null ? "" : query.replaceAll("\\s+", " ").trim();
        if (safe.isBlank()) {
            return new QueryExpansionResult("", false, null, null, "blank_query");
        }
        String requestedModel = env == null
                ? "gemini-2.5-flash"
                : env.getProperty("gemini.gateway.models.search-expansion",
                        env.getProperty("gemini.gateway.models.default", "gemini-2.5-flash"));
        boolean optIn = env != null && Boolean.TRUE.equals(
                env.getProperty("gemini.search.augmentation.expansion-enabled", Boolean.class, false));
        long budgetMs = budget == null ? 0L : budget.toMillis();
        if (optIn && gateway != null && budgetMs >= 1_500L) {
            try {
                Duration wait = Duration.ofMillis(Math.min(2_500L, budgetMs - 300L));
                GeminiGateway.SearchExpansion expansion = gateway.expandSearchQueryOnce(safe).block(wait);
                if (expansion != null && expansion.query() != null && !expansion.query().isBlank()) {
                    String candidate = expansion.query().trim();
                    if (!candidate.equalsIgnoreCase(safe)
                            && SearchQueryConstraints.preserves(safe, candidate)
                            && preservesBaseTerms(safe, candidate)) {
                        String observed = expansion.status() != null ? expansion.status().model() : null;
                        return new QueryExpansionResult(candidate, true, requestedModel, observed, "");
                    }
                    return new QueryExpansionResult(safe, false, requestedModel, null, "expansion_constraint_rejected");
                }
                String fb = expansion != null && expansion.status() != null
                        && expansion.status().fallbackReason() != null && !expansion.status().fallbackReason().isBlank()
                        ? expansion.status().fallbackReason()
                        : "gemini_expansion_unavailable";
                return deterministicVariant(safe, budgetMs, requestedModel, fb);
            } catch (RuntimeException unavailable) {
                return deterministicVariant(safe, budgetMs, requestedModel, "gemini_expansion_error");
            }
        }
        return deterministicVariant(safe, budgetMs, requestedModel, optIn ? "gateway_or_budget_unavailable" : "deterministic_variant");
    }

    private QueryExpansionResult deterministicVariant(String safe, long budgetMs, String requestedModel, String reason) {
        var plan = AdaptiveSearchQueryVariants.plan(safe, List.of(), new AdaptiveSearchQueryVariants.Options(
                AdaptiveSearchQueryVariants.Provider.BRAVE, true, 2,
                Math.max(500L, budgetMs), Math.max(500L, budgetMs), 300L, false, true, false));
        String variant = plan.variants().stream()
                .filter(v -> v != null && !v.isBlank() && !v.equalsIgnoreCase(safe)
                        && SearchQueryConstraints.preserves(safe, v)
                        && preservesBaseTerms(safe, v))
                .findFirst()
                .orElse(safe);
        boolean changed = !variant.equalsIgnoreCase(safe);
        return new QueryExpansionResult(variant, changed, requestedModel, null, reason);
    }

    /** Deduplicate canonical URLs/titles, verify cross-source host corroboration, and evaluate freshness/conflict. */
    public CrossCheckResult deduplicateAndCrossCheck(
            List<ProductAgent.Citation> primary,
            List<ProductAgent.Citation> secondary,
            List<String> snippets,
            String query) {
        List<ProductAgent.Citation> merged = new ArrayList<>();
        if (primary != null) merged.addAll(primary);
        if (secondary != null) merged.addAll(secondary);

        Set<String> seenUrls = new LinkedHashSet<>();
        Set<String> seenTitles = new LinkedHashSet<>();
        Set<String> distinctHosts = new LinkedHashSet<>();
        List<ProductAgent.Citation> deduped = new ArrayList<>();
        int dupCount = 0;

        for (ProductAgent.Citation c : merged) {
            if (c == null || !SearchFallbackChain.safeUrl(c.url())) {
                continue;
            }
            String canonUrl = canonicalizeUrl(c.url());
            String normTitle = normalizeTitle(c.title());
            if (!seenUrls.add(canonUrl) || (!normTitle.isBlank() && normTitle.length() >= 12 && !seenTitles.add(normTitle))) {
                dupCount++;
                continue;
            }
            deduped.add(c);
            String host = extractHost(canonUrl);
            if (!host.isBlank()) {
                distinctHosts.add(host);
            }
            if (deduped.size() >= 8) {
                break;
            }
        }

        var volatility = SearchVolatilityClassifier.classify(query);
        boolean conflict = SearchVolatilityClassifier.detectSnippetConflict(snippets);
        String freshnessState = conflict ? "CONFLICT_DETECTED"
                : volatility == SearchVolatilityClassifier.VolatilityClass.VOLATILE_FACT
                ? (distinctHosts.size() >= 2 ? "FRESH_VERIFIED" : "UNVERIFIED_RECENCY")
                : (deduped.isEmpty() ? "NOT_APPLICABLE" : "BASELINE_GROUNDED");

        return new CrossCheckResult(
                List.copyOf(deduped),
                dupCount,
                distinctHosts.size(),
                conflict,
                true,
                freshnessState
        );
    }

    /** Bounded 1-step re-exploration check when evidence is insufficient and failure is retryable. */
    public boolean shouldReexplore(
            String query,
            List<ProductAgent.Citation> current,
            String failureReason,
            Duration remaining) {
        if (remaining == null || remaining.toMillis() < 2_000L) {
            return false;
        }
        String normReason = failureReason == null ? "" : failureReason.trim().toLowerCase(Locale.ROOT);
        if (!normReason.isBlank() && NON_RETRYABLE_REASONS.contains(normReason)) {
            return false;
        }
        int count = current == null ? 0 : current.size();
        if (count == 0) {
            return true;
        }
        var volatility = SearchVolatilityClassifier.classify(query);
        if (volatility == SearchVolatilityClassifier.VolatilityClass.VOLATILE_FACT) {
            long distinctHosts = current.stream()
                    .filter(c -> c != null && SearchFallbackChain.safeUrl(c.url()))
                    .map(c -> extractHost(canonicalizeUrl(c.url())))
                    .filter(h -> !h.isBlank())
                    .distinct()
                    .count();
            return distinctHosts < 2;
        }
        return count < 2;
    }

    public static void emitToTraceStore(AugmentationTrace trace) {
        if (trace == null) return;
        trace.toTraceMap().forEach(TraceStore::put);
    }

    static String canonicalizeUrl(String rawUrl) {
        if (rawUrl == null) return "";
        try {
            URI uri = URI.create(rawUrl.trim());
            String scheme = uri.getScheme() == null ? "https" : uri.getScheme().toLowerCase(Locale.ROOT);
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(Locale.ROOT);
            if (host.startsWith("www.")) host = host.substring(4);
            String path = uri.getRawPath() == null ? "" : uri.getRawPath().replaceAll("/+$", "");
            String query = filterTrackingQuery(uri.getRawQuery());
            return scheme + "://" + host + path + (query.isEmpty() ? "" : "?" + query);
        } catch (IllegalArgumentException invalid) {
            return rawUrl.trim();
        }
    }

    private static String filterTrackingQuery(String rawQuery) {
        if (rawQuery == null || rawQuery.isBlank()) return "";
        List<String> kept = new ArrayList<>();
        for (String param : rawQuery.split("&")) {
            String lower = param.toLowerCase(Locale.ROOT);
            if (lower.startsWith("utm_") || lower.startsWith("fbclid=") || lower.startsWith("gclid=")) {
                continue;
            }
            if (!param.isBlank()) kept.add(param);
        }
        return String.join("&", kept);
    }

    private static String extractHost(String url) {
        try {
            String host = URI.create(url).getHost();
            if (host == null) return "";
            String lower = host.toLowerCase(Locale.ROOT);
            return lower.startsWith("www.") ? lower.substring(4) : lower;
        } catch (IllegalArgumentException invalid) {
            return "";
        }
    }

    private static String normalizeTitle(String title) {
        if (title == null) return "";
        return title.toLowerCase(Locale.ROOT).replaceAll("[\\p{Punct}\\s]+", " ").trim();
    }

    private static boolean preservesBaseTerms(String original, String candidate) {
        Set<String> proposed = Set.of(candidate.toLowerCase(Locale.ROOT).strip().split("\\s+"));
        for (String term : original.toLowerCase(Locale.ROOT).strip().split("\\s+")) {
            if (!term.isBlank() && !proposed.contains(term)) {
                return false;
            }
        }
        return true;
    }
}
