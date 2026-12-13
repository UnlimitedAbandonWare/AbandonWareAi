package com.example.lms.agent;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import com.example.lms.agent.KnowledgeGapLogger.GapEvent;
import com.example.lms.dto.learning.EvidenceSnippet;
import com.example.lms.dto.learning.LearningEvent;
import com.example.lms.learning.gemini.GeminiCurationService;
import com.example.lms.search.QueryExpander;
import com.example.lms.search.SmartQueryPlanner;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.trace.SafeRedactor;
import dev.langchain4j.rag.content.Content;
import lombok.RequiredArgsConstructor;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;



/**
 * The AutonomousExplorationService periodically analyses logged knowledge gap events and proactively
 * performs internal research to fill those gaps.  It uses the existing SmartQueryPlanner,
 * QueryExpander and HybridRetriever to formulate and execute searches without direct user
 * interaction.  The retrieved evidence is passed into the Gemini curation pipeline to extract
 * structured knowledge and update the knowledge base.
 */
@Service
@RequiredArgsConstructor
@ConditionalOnProperty(prefix = "agent.autonomous-exploration", name = "enabled", havingValue = "true", matchIfMissing = false)
public class AutonomousExplorationService {
    private static final Logger log = LoggerFactory.getLogger(AutonomousExplorationService.class);

    private final KnowledgeGapLogger gapLogger;
    private final SmartQueryPlanner planner;
    private final QueryExpander expander;
    private final HybridRetriever hybridRetriever;
    private final GeminiCurationService geminiCurationService;
    private final FreeTierApiThrottleService throttleService;

    @org.springframework.beans.factory.annotation.Value("${agent.autonomous-exploration.external-curation-allowed:false}")
    private boolean externalCurationAllowed = false;

    @org.springframework.beans.factory.annotation.Value("${agent.autonomous-exploration.external-web-allowed:false}")
    private boolean externalWebAllowed = false;

    /**
     * Scheduled method that processes one knowledge gap at a time.  Runs periodically with
     * configurable delay.  If no gaps are recorded or the throttle denies API usage, the cycle
     * exits early.
     */
    @Scheduled(initialDelayString = "${agent.autonomous-exploration.initial-delay-ms:60000}",
            fixedDelayString = "${agent.autonomous-exploration.period-ms:900000}")
    public void explore() {
        try {
            if (!externalCurationAllowed) {
                log.debug("[AutonomousExploration] External curation consent disabled; skip cycle before planning or search");
                return;
            }
            Optional<KnowledgeGapLogger.GapEvent> maybeGap = gapLogger.poll();
            if (maybeGap.isEmpty()) {
                return;
            }
            KnowledgeGapLogger.GapEvent gap = maybeGap.get();
            if (isSensitiveOrBlockedQuery(gap.getQuery())) {
                log.info("[AutonomousExploration] Skip private or search-prohibited gap queryHash12={}",
                        SafeRedactor.hash12(gap.getQuery()));
                return;
            }
            log.info("[AutonomousExploration] Exploring knowledge gap: queryHash={}, queryLength={}, domainHash={} domainLength={} subjectHash={} subjectLength={}",
                    SafeRedactor.hashValue(gap.getQuery()), gap.getQuery().length(),
                    SafeRedactor.hashValue(gap.getDomain()), gap.getDomain().length(),
                    SafeRedactor.hashValue(gap.getSubject()), gap.getSubject().length());

            // 1. Plan core queries based on the gap query
            List<String> coreQueries = planner.plan(gap.getQuery());
            if (coreQueries == null || coreQueries.isEmpty()) {
                coreQueries = List.of(gap.getQuery());
            }
            // 2. Expand the queries with additional keywords.  We do not yet have snippets at this point,
            //    so pass an empty list to the expander.  The expander caches results and returns
            //    short keyword suggestions.
            Set<String> allQueries = new LinkedHashSet<>(coreQueries);
            for (String q : coreQueries) {
                try {
                    allQueries.addAll(expander.expand(q, List.of()));
                } catch (Exception e) {
                    log.warn("[AutonomousExploration] Query expansion failed queryHash12={} queryLength={} errorHash={} errorLength={}",
                            com.example.lms.trace.SafeRedactor.hash12(q), q == null ? 0 : q.length(),
                            SafeRedactor.hashValue(messageOf(e)), messageLength(e));
                }
            }
            // 3. Perform hybrid retrieval across web and vector DB sources
            List<Content> results;
            try {
                java.util.Map<String, Object> retrieveMeta = new java.util.LinkedHashMap<>();
                retrieveMeta.put("allowRag", "true");
                retrieveMeta.put("allowWeb", String.valueOf(externalWebAllowed));
                retrieveMeta.put("useWebSearch", String.valueOf(externalWebAllowed));
                retrieveMeta.put("enableSelfAsk", "false");
                retrieveMeta.put("enableAnalyze", "false");
                results = hybridRetriever.retrieveAll(new ArrayList<>(allQueries), 5, null, retrieveMeta);
            } catch (Exception e) {
                log.warn("[AutonomousExploration] Retrieval failed. errorHash={} errorLength={}",
                        SafeRedactor.hashValue(messageOf(e)), messageLength(e));
                return;
            }
            if (results == null || results.isEmpty()) {
                log.info("[AutonomousExploration] No evidence found queryHash12={} queryLength={}", com.example.lms.trace.SafeRedactor.hash12(gap.getQuery()), gap.getQuery() == null ? 0 : gap.getQuery().length());
                return;
            }
            // 4. Convert results into evidence snippets using TextSegment text and public metadata locators.
            List<EvidenceSnippet> evidence = new ArrayList<>();
            for (Content c : results) {
                toVerifiedSnippet(c).ifPresent(evidence::add);
            }
            List<EvidenceSnippet> publicEvidence = evidence.stream()
                    .filter(e -> e.url() != null && !e.url().isBlank())
                    .toList();
            if (publicEvidence.isEmpty()) {
                log.info("[AutonomousExploration] Skip external curation: no grounded public URL evidence queryHash12={}",
                        SafeRedactor.hash12(gap.getQuery()));
                return;
            }
            if (!externalCurationAllowed) {
                log.info("[AutonomousExploration] External curation consent disabled; local extraction only count={}",
                        publicEvidence.size());
                return;
            }
            // 5. Build a learning event using ONLY public URL-grounded excerpts.
            LearningEvent event = new LearningEvent(
                    "auto-" + Instant.now().toEpochMilli(),
                    gap.getQuery(),
                    "", // no finalized answer; this will be replaced by curation
                    publicEvidence,
                    List.of(),
                    0.0,
                    0.0
            );
            // 6. Ensure we stay within the free-tier limits before calling the Gemini API
            if (throttleService != null && !throttleService.canProceed()) {
                log.info("[AutonomousExploration] Skipping curation due to throttle limits");
                return;
            }
            // 7. Invoke the curation service.  Best-effort: any exceptions are logged and do not
            //    propagate.
            try {
                geminiCurationService.ingest(event);
            } catch (Exception e) {
                log.warn("[AutonomousExploration] Curation failed. errorHash={} errorLength={}",
                        SafeRedactor.hashValue(messageOf(e)), messageLength(e));
            }
        } catch (Exception ex) {
            log.error("[AutonomousExploration] Unexpected error type={} errorHash={} errorLength={}",
                    ex.getClass().getSimpleName(), SafeRedactor.hashValue(messageOf(ex)), messageLength(ex));
        }
    }

    static Optional<EvidenceSnippet> toVerifiedSnippet(Content c) {
        if (c == null || c.textSegment() == null) {
            return Optional.empty();
        }
        String text = c.textSegment().text();
        if (text == null || text.isBlank()) {
            return Optional.empty();
        }
        java.util.Map<String, Object> meta = com.example.lms.util.MetadataUtils.toMap(c.textSegment().metadata());
        String rawSource = stringMeta(meta, "source");
        if ("attachment".equalsIgnoreCase(rawSource) || !isBlank(stringMeta(meta, "attachmentId"))) {
            return Optional.empty();
        }
        String url = sanitizePublicUrl(firstNonBlankMeta(meta, "url", "link", "source", "uri", "document_url"));
        String title = sanitizeTitle(firstNonBlankMeta(meta, "title", "document_title", "name"));
        String tier = resolveCredibilityTier(meta, url);
        return Optional.of(new EvidenceSnippet(url, title, text.trim(), tier));
    }

    private static final java.util.regex.Pattern PII_OR_OAUTH_QUERY = java.util.regex.Pattern.compile(
            "(?iu)(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"
                    + "|\\b(?:access_token|refresh_token|id_token|client_secret|oauth|code=|state=)\\b"
                    + "|\\b(?:\\d{2,3}-\\d{3,4}-\\d{4}|\\d{6}-?[1-4]\\d{6})\\b)");

    static boolean isSensitiveOrBlockedQuery(String query) {
        if (query == null || query.isBlank()) {
            return true;
        }
        String lower = query.toLowerCase(java.util.Locale.ROOT);
        if (lower.contains("no-search") || lower.contains("검색 금지") || lower.contains("검색금지")
                || lower.contains("검색하지 마") || lower.contains("내부만") || lower.contains("internal-only")
                || lower.contains("password") || lower.contains("secret") || lower.contains("api_key")
                || lower.contains("bearer ") || lower.contains("개인정보")) {
            return true;
        }
        return PII_OR_OAUTH_QUERY.matcher(query).find();
    }

    private static String firstNonBlankMeta(java.util.Map<String, Object> meta, String... keys) {
        if (meta == null || meta.isEmpty() || keys == null) return "";
        for (String key : keys) {
            String v = stringMeta(meta, key);
            if (!v.isBlank()) return v;
        }
        return "";
    }

    private static String stringMeta(java.util.Map<String, Object> meta, String key) {
        if (meta == null || key == null) return "";
        Object val = meta.get(key);
        return val == null ? "" : String.valueOf(val).trim();
    }

    private static String sanitizePublicUrl(String raw) {
        String sanitized = com.example.lms.service.rag.RagEvidenceAttributionService.sanitizePublicUrl(raw);
        if (sanitized == null || sanitized.isBlank()) {
            return "";
        }
        try {
            java.net.URI uri = java.net.URI.create(sanitized);
            String host = uri.getHost();
            if (host == null || isPrivateOrReservedHost(host.toLowerCase(java.util.Locale.ROOT))) {
                return "";
            }
            return sanitized;
        } catch (IllegalArgumentException invalid) {
            return "";
        }
    }

    private static boolean isPrivateOrReservedHost(String hostLower) {
        if ("localhost".equals(hostLower) || hostLower.endsWith(".localhost")
                || hostLower.endsWith(".local") || hostLower.endsWith(".internal")
                || hostLower.contains(":") || hostLower.matches("[0-9.]+")) {
            return true;
        }
        try {
            java.net.InetAddress[] addrs = java.net.InetAddress.getAllByName(hostLower);
            for (java.net.InetAddress addr : addrs) {
                if (addr.isAnyLocalAddress() || addr.isLoopbackAddress() || addr.isSiteLocalAddress()
                        || addr.isLinkLocalAddress() || addr.isMulticastAddress()) {
                    return true;
                }
            }
        } catch (java.net.UnknownHostException ignored) {
            // Unresolved public-syntax domains remain covered by literal IP/reserved host rejection above.
        }
        return false;
    }

    private static String sanitizeTitle(String title) {
        if (title == null || title.isBlank()) return "";
        String clean = title.replaceAll("[\\r\\n\\t]+", " ").trim();
        return clean.length() <= 160 ? clean : clean.substring(0, 160).trim();
    }

    private static String resolveCredibilityTier(java.util.Map<String, Object> meta, String url) {
        if (url == null || url.isBlank()) return "UNVERIFIED";
        String raw = firstNonBlankMeta(meta, "credibilityTier", "credibility");
        if ("OFFICIAL".equalsIgnoreCase(raw) || "REPUTABLE".equalsIgnoreCase(raw) || "MIXED".equalsIgnoreCase(raw)) {
            return raw.toUpperCase(java.util.Locale.ROOT);
        }
        return "UNVERIFIED";
    }

    private static boolean isBlank(String s) {
        return s == null || s.isBlank();
    }

    private static String messageOf(Throwable t) {
        return t == null ? null : t.getMessage();
    }

    private static int messageLength(Throwable t) {
        String message = messageOf(t);
        return message == null ? 0 : message.length();
    }
}
