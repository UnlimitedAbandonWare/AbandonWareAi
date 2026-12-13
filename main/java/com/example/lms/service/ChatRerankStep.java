package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.search.probe.EvidenceSignals;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HtmlTextUtil;
import com.example.lms.util.QueryTypeHeuristics;
import dev.langchain4j.rag.content.Content;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.BiFunction;
import java.util.regex.Pattern;

/** Selects the evidence passed from initial retrieval to the rest of the chat workflow. */
final class ChatRerankStep {
    private static final Logger LOG = LoggerFactory.getLogger(ChatWorkflow.class);
    private static final Pattern PROFILE_PATH = Pattern.compile(
            "(?i)^https?://[^/?#]+/(?:[^?#]*/)?(?:profile|about|artist|bio)(?:\\.[a-z0-9]+)?(?:[/#?]|$)");
    private static final Pattern TOPIC_WORD_SEPARATOR = Pattern.compile("[^\\p{L}\\p{N}]+");
    private static final Pattern INTERROGATIVE_QUERY_PREFIX = Pattern.compile(
            "(?iu)^\\s*(?:what|which|who|whom|whose|where|when|why|how|is|are|can|could|does|do|did|should|will|would"
                    + "|무엇|뭐|어디|언제|누구|왜|어떻게|어느|무슨)(?:\\b|\\s)");
    private static final Pattern MID_SENTENCE_PROPER_WORD = Pattern.compile(
            "(?U)[\\p{L},;:)\\-\"']\\s+(\\p{Lu}[\\p{Ll}\\p{Lo}\\p{M}]{2,})");
    private static final Pattern TITLE_PROPER_WORD = Pattern.compile(
            "(?U)(?:^|\\s)(\\p{Lu}[\\p{Ll}\\p{Lo}\\p{M}]{2,})");
    private static final String KOREAN_PARTICLE_TRAILER =
            "(?:이랑|하고|에서|에게|한테|으로서|으로써|처럼|보다|부터|까지|조차|마저|밖에|으로|랑"
                    + "|은|는|이|가|을|를|의|에|도|만|로|와|과)?";

    private ChatRerankStep() {}

    record Result(int keepN, List<Content> topDocs) {}

    static boolean isEnabled(RerankKnobResolver.Resolved knobs, OrchestrationHints hints) {
        return !Boolean.FALSE.equals(knobs.crossEncoderEnabled())
                && (hints == null || hints.isEnableCrossEncoder());
    }

    static Result run(String query, List<Content> fused, boolean retrievalCompleted, boolean reusePriorWebEvidence,
                      int defaultKeepN, RerankKnobResolver.Resolved knobs, OrchestrationSignals signals,
                      OrchestrationHints hints, Map<String, Set<String>> rules,
                      BiFunction<String, Boolean, CrossEncoderReranker> selectReranker) {
        return run(query, fused, retrievalCompleted, reusePriorWebEvidence, defaultKeepN, knobs,
                signals, hints, rules, selectReranker, true);
    }

    static Result run(String query, List<Content> fused, boolean retrievalCompleted, boolean reusePriorWebEvidence,
                      int defaultKeepN, RerankKnobResolver.Resolved knobs, OrchestrationSignals signals,
                      OrchestrationHints hints, Map<String, Set<String>> rules,
                      BiFunction<String, Boolean, CrossEncoderReranker> selectReranker, boolean freshWebSearch) {
        return run(query, fused, retrievalCompleted, reusePriorWebEvidence, defaultKeepN, knobs,
                signals, hints, rules, selectReranker, freshWebSearch, false);
    }

    static Result run(String query, List<Content> fused, boolean retrievalCompleted, boolean reusePriorWebEvidence,
                      int defaultKeepN, RerankKnobResolver.Resolved knobs, OrchestrationSignals signals,
                      OrchestrationHints hints, Map<String, Set<String>> rules,
                      BiFunction<String, Boolean, CrossEncoderReranker> selectReranker, boolean freshWebSearch,
                      boolean skipScoringForBudget) {
        long rerankStartedNs = System.nanoTime();
        try {
            return runMeasured(query, fused, retrievalCompleted, reusePriorWebEvidence, defaultKeepN,
                    knobs, signals, hints, rules, selectReranker, freshWebSearch, skipScoringForBudget);
        } finally {
            try {
                TraceStore.put("rag.pipeline.preparation.rerank.latencyMs",
                        Math.max(0L, (System.nanoTime() - rerankStartedNs) / 1_000_000L));
            } catch (Exception ignored) {
                ChatWorkflowTraceSuppressions.traceSuppressed("rerank.latencyTrace", ignored);
            }
        }
    }

    private static Result runMeasured(String query, List<Content> fused, boolean retrievalCompleted,
                                      boolean reusePriorWebEvidence, int defaultKeepN,
                                      RerankKnobResolver.Resolved knobs, OrchestrationSignals signals,
                                      OrchestrationHints hints, Map<String, Set<String>> rules,
                                      BiFunction<String, Boolean, CrossEncoderReranker> selectReranker,
                                      boolean freshWebSearch, boolean skipScoringForBudget) {
        int keepN = resolveKeepN(defaultKeepN, knobs.topK(), signals, hints);
        if (!retrievalCompleted || fused == null || fused.isEmpty()) {
            return new Result(keepN, List.of());
        }
        if (reusePriorWebEvidence || !isEnabled(knobs, hints)) {
            List<Content> topDocs = firstDocuments(fused, keepN);
            try {
                TraceStore.put("rerank", Boolean.FALSE.equals(knobs.crossEncoderEnabled())
                        ? "skipped_by_plan" : "skipped_by_plate");
            } catch (Exception ignored) {
                ChatWorkflowTraceSuppressions.traceSuppressed("rerank.skippedTrace", ignored);
            }
            return new Result(keepN, preserveSameUrlReconciled(fused, topDocs, keepN, null, Set.of()));
        }

        Content identity = freshWebSearch && keepN >= 2 ? directIdentityCandidate(query, fused) : null;
        List<Content> candidates = skipScoringForBudget ? fused
                : selectCandidates(query, preserveIdentity(fused, identity, keepN), keepN, knobs, identity);
        QueryIntentSignals.IntentSignalResult comparisonIntent = comparisonIntent(query);
        List<Content> topDocs;
        if (candidates.size() <= 1 || ("LITE_RAG".equals(TraceStore.get("rag.dynamic.route"))
                && fused.size() <= keepN && comparisonIntent != null && !comparisonIntent.comparisonDetected())) {
            TraceStore.put("rerank", "skipped_sufficient_lite");
            topDocs = firstDocuments(candidates, keepN);
        } else if (skipScoringForBudget) {
            // Only scoring is optional. Preserve comparison coverage from the admitted pool below.
            TraceStore.put("rerank", "skipped_budget_low");
            topDocs = firstDocuments(fused, keepN);
        } else {
            topDocs = rerank(query, candidates, keepN, rules, knobs, selectReranker);
        }
        if ((topDocs == null || topDocs.isEmpty()) && !candidates.isEmpty()) {
            try {
                TraceStore.put("rerank.fallback", true);
                TraceStore.putIfAbsent("rerank.fallback.reason", "empty");
            } catch (Exception ignored) {
                ChatWorkflowTraceSuppressions.traceSuppressed("rerank.emptyFallbackTrace", ignored);
            }
            topDocs = firstDocuments(candidates, keepN);
        }
        topDocs = preserveIdentity(firstDocuments(topDocs, keepN), identity, keepN);
        Set<String> anchors = comparisonAnchors(comparisonIntent);
        // The encoder budget limits scoring, not which admitted passages can cover a missing operand.
        topDocs = preserveComparisonOperands(anchors, fused, topDocs, keepN, identity);
        return new Result(keepN, preserveSameUrlReconciled(fused, topDocs, keepN, identity, anchors));
    }

    private static Content directIdentityCandidate(String query, List<Content> documents) {
        String name = QueryTypeHeuristics.unqualifiedDefinitionName(query);
        if (name == null) {
            return null;
        }
        Pattern exactMention = Pattern.compile("(?iu)(?<![\\p{L}\\p{N}])" + Pattern.quote(name)
                + "(?=" + KOREAN_PARTICLE_TRAILER + "(?![\\p{L}\\p{N}]))");
        return documents.stream().filter(doc -> hasIdentityTitle(doc, name, exactMention)).findFirst().orElse(null);
    }

    private static boolean hasIdentityTitle(Content doc, String name, Pattern exactMention) {
        if (doc == null || doc.textSegment() == null || doc.textSegment().metadata() == null) {
            return false;
        }
        var segment = doc.textSegment();
        Map<String, Object> metadata = segment.metadata().toMap();
        Object locator = metadata.get("url");
        if (!(locator instanceof String url) || !(url.startsWith("https://") || url.startsWith("http://"))) {
            return false;
        }
        Object label = metadata.get("title");
        String title = label instanceof String explicit ? explicit : HtmlTextUtil.extractAnchorText(segment.text());
        if (title == null || !exactMention.matcher(HtmlTextUtil.stripAndCollapse(segment.text())).find()) {
            return false;
        }
        String displayTitle = HtmlTextUtil.stripAndCollapse(title);
        return name.equalsIgnoreCase(displayTitle.replaceFirst("[.!]$", ""))
                || (PROFILE_PATH.matcher(url).find() && exactMention.matcher(displayTitle).find());
    }

    /** Keep at most one exact identity candidate within the current cap. Other ranks stay stable. */
    private static List<Content> preserveIdentity(List<Content> documents, Content identity, int cap) {
        if (identity == null) {
            return documents;
        }
        int index = documents.indexOf(identity);
        if (index >= 0 && index < cap) {
            return documents;
        }
        List<Content> ordered = new ArrayList<>(documents);
        if (index >= 0) {
            ordered.remove(index);
            ordered.add(cap - 1, identity);
        } else {
            int slot = Math.min(cap - 1, ordered.size());
            if (slot < ordered.size()) {
                ordered.set(slot, identity);
            } else {
                ordered.add(identity);
            }
        }
        return ordered;
    }

    private static QueryIntentSignals.IntentSignalResult comparisonIntent(String query) {
        try {
            return QueryIntentSignals.analyze(query);
        } catch (Exception failure) {
            ChatWorkflowTraceSuppressions.traceSuppressed("rerank.comparisonIntent", failure);
            return null;
        }
    }

    private static List<Content> preserveSameUrlReconciled(List<Content> fused, List<Content> topDocs,
                                                          int keepN, Content identity, Set<String> anchors) {
        List<Content> selected = new ArrayList<>(topDocs);
        for (Content candidate : fused) {
            if (!isSameUrlReconciled(candidate) || selected.contains(candidate)) {
                continue;
            }
            if (selected.size() < keepN) {
                selected.add(candidate);
            } else {
                int slot = replaceableIndex(selected, anchors, identity, true);
                if (slot >= 0) {
                    selected.set(slot, candidate);
                }
            }
        }
        return List.copyOf(selected);
    }

    private static boolean isSameUrlReconciled(Content content) {
        if (content == null || content.textSegment() == null || content.textSegment().metadata() == null) {
            return false;
        }
        var metadata = content.textSegment().metadata().toMap();
        return "true".equals(metadata.get("sameUrlUpdated")) || "true".equals(metadata.get("sameUrlConflict"));
    }

    private static Set<String> comparisonAnchors(QueryIntentSignals.IntentSignalResult intent) {
        if (intent == null || !intent.comparisonDetected()) {
            return Set.of();
        }
        LinkedHashSet<String> anchors = new LinkedHashSet<>();
        for (String operand : intent.comparisonOperands()) {
            if (operand != null && operand.strip().length() >= 2) {
                anchors.add(operand.strip());
            }
            if (anchors.size() >= 4) {
                break;
            }
        }
        return anchors;
    }

    /**
     * Structural comparison questions need evidence for each compared operand. Encoder noise may
     * otherwise evict a retrieved operand-bearing document even though retrieval already admitted it.
     * This rescues only explicit comparison operands and only displaces documents that are not the
     * sole carrier of an already-covered operand.
     */
    private static List<Content> preserveComparisonOperands(Set<String> anchors, List<Content> candidates,
            List<Content> topDocs, int keepN, Content identity) {
        if (anchors.isEmpty() || candidates.isEmpty() || keepN <= 0) {
            return topDocs;
        }

        List<Content> result = new ArrayList<>(topDocs.stream().limit(keepN).toList());
        int rescued = 0;
        for (String anchor : anchors) {
            if (countAnchorMatches(result, anchor) > 0) {
                continue;
            }
            Content match = firstUnselectedAnchorMatch(candidates, result, anchor);
            if (match == null) {
                continue;
            }
            if (result.size() < keepN) {
                result.add(match);
            } else {
                int replaceAt = replaceableIndex(result, anchors, identity, false);
                if (replaceAt < 0) {
                    continue;
                }
                result.set(replaceAt, match);
            }
            rescued++;
        }
        for (Content candidate : candidates) {
            if (result.size() >= Math.min(keepN, candidates.size())) {
                break;
            }
            if (candidate == null || result.contains(candidate) || anchors.stream().noneMatch(anchor -> mentionsAnchor(candidate, anchor))) {
                continue;
            }
            result.add(candidate);
        }
        if (rescued > 0) {
            try {
                TraceStore.put("rerank.comparisonAnchorRescued", rescued);
            } catch (Exception ignored) {
                ChatWorkflowTraceSuppressions.traceSuppressed("rerank.comparisonAnchorTrace", ignored);
            }
        }
        return List.copyOf(result);
    }

    private static Content firstUnselectedAnchorMatch(List<Content> candidates, List<Content> selected, String anchor) {
        for (Content candidate : candidates) {
            if (candidate != null && !selected.contains(candidate) && mentionsAnchor(candidate, anchor)) {
                return candidate;
            }
        }
        return null;
    }

    private static int replaceableIndex(List<Content> documents, Set<String> anchors,
                                        Content identity, boolean protectSameUrl) {
        for (int index = documents.size() - 1; index >= 0; index--) {
            Content document = documents.get(index);
            if (document == identity || (protectSameUrl && isSameUrlReconciled(document))) {
                continue;
            }
            boolean soleCarrier = false;
            for (String anchor : anchors) {
                if (mentionsAnchor(document, anchor) && countAnchorMatches(documents, anchor) <= 1) {
                    soleCarrier = true;
                    break;
                }
            }
            if (!soleCarrier) {
                return index;
            }
        }
        return -1;
    }

    private static int countAnchorMatches(List<Content> documents, String anchor) {
        int count = 0;
        for (Content document : documents) {
            if (mentionsAnchor(document, anchor)) {
                count++;
            }
        }
        return count;
    }

    private static boolean mentionsAnchor(Content document, String anchor) {
        if (document == null || anchor == null || anchor.isBlank()) {
            return false;
        }
        String quoted = Arrays.stream(anchor.strip().split("\\s+"))
                .filter(part -> !part.isBlank())
                .map(Pattern::quote)
                .reduce((left, right) -> left + "\\s+" + right)
                .orElse("");
        if (quoted.isBlank()) {
            return false;
        }
        Pattern mention = Pattern.compile("(?iu)(?<![\\p{L}\\p{N}])" + quoted
                + "(?=" + KOREAN_PARTICLE_TRAILER + "(?![\\p{L}\\p{N}]))");
        return mention.matcher(anchorText(document)).find();
    }

    private static String anchorText(Content document) {
        StringBuilder text = new StringBuilder();
        try {
            if (document.textSegment() != null) {
                text.append(HtmlTextUtil.stripAndCollapse(document.textSegment().text()));
                if (document.textSegment().metadata() != null) {
                    Object title = document.textSegment().metadata().toMap().get("title");
                    if (title instanceof String explicit && !explicit.isBlank()) {
                        text.append(' ').append(HtmlTextUtil.stripAndCollapse(explicit));
                    }
                }
            }
        } catch (Exception failure) {
            ChatWorkflowTraceSuppressions.traceSuppressed("rerank.anchorText", failure);
        }
        return text.toString();
    }

    private static int resolveKeepN(int keepN, Integer plannedKeepN, OrchestrationSignals signals,
                                    OrchestrationHints hints) {
        try {
            if (plannedKeepN != null && plannedKeepN > 0) {
                keepN = Math.max(1, plannedKeepN);
                TraceStore.put("rerank.keepN.override", keepN);
            }
        } catch (Exception ignored) {
            ChatWorkflowTraceSuppressions.traceSuppressed("rerank.keepNOverrideTrace", ignored);
        }
        if ((signals != null && signals.auxLlmDown())
                || (hints != null && (hints.isNightmareMode() || hints.isCompressionMode() || hints.isStrikeMode()))
                || signals.compressionMode()) {
            keepN = Math.min(keepN, 3);
        }
        return keepN;
    }

    private static List<Content> selectCandidates(String query, List<Content> fused, int keepN,
                                                  RerankKnobResolver.Resolved knobs, Content identity) {
        int candidateCap = fused.size();
        try {
            if (knobs.ceTopK() != null && knobs.ceTopK() > 0) {
                candidateCap = Math.max(keepN, Math.min(candidateCap, knobs.ceTopK()));
                TraceStore.put("rerank.ce.candidateCap", candidateCap);
                TraceStore.put("rerank.ce.candidateCap.override", knobs.ceTopK());
            } else if (knobs.topK() != null && knobs.topK() > 0) {
                candidateCap = Math.max(keepN, Math.min(candidateCap, Math.max(keepN * 2, keepN)));
                TraceStore.put("rerank.ce.candidateCap", candidateCap);
            }
        } catch (Exception ignored) {
            ChatWorkflowTraceSuppressions.traceSuppressed("rerank.candidateCapTrace", ignored);
        }
        return candidateCap < fused.size()
                ? preserveLocatorPassages(query, fused, candidateCap, identity) : fused;
    }

    private static List<Content> preserveLocatorPassages(String query, List<Content> ranked, int cap, Content identity) {
        List<Content> prefix = ranked.subList(0, cap);
        if (locatorScanStopped()) {
            return prefix;
        }
        List<String> queryTerms = topicTerms(query);
        if (queryTerms.size() < 2) {
            return prefix;
        }
        List<String> queryWords = lowerCaseTerms(queryTerms);
        Set<String> queryPhrases = topicPhrases(queryWords);
        List<String> anchors = lowerCaseTerms(queryTerms.stream()
                .filter(word -> Character.isUpperCase(word.codePointAt(0))
                        || word.codePoints().anyMatch(Character::isDigit))
                .toList());
        Set<Integer> protectedRanks = new LinkedHashSet<>();
        Set<String> protectedLocators = new LinkedHashSet<>();
        // The exact identity already admitted to the prefix owns its locator's protected slot.
        if (identity != null) {
            protectedLocators.add(locatorKey(identity));
        }
        boolean identityProtected = false;
        for (int rank = 0; rank < ranked.size(); rank++) {
            if (locatorScanStopped()) {
                return prefix;
            }
            Content doc = ranked.get(rank);
            if (identity != null && doc == identity) {
                if (identityProtected) {
                    continue;
                }
                identityProtected = true;
            } else {
                String key = locatorKey(doc);
                if (key.isEmpty() || key.startsWith("text-citation:") || protectedLocators.contains(key)
                        || !matchesLocatorPassage(query, doc, key, queryWords, queryPhrases, anchors)) {
                    continue;
                }
                protectedLocators.add(key);
            }
            protectedRanks.add(rank);
            if (protectedRanks.size() > cap) {
                return prefix;
            }
        }

        if (locatorScanStopped() || protectedRanks.stream().allMatch(rank -> rank < cap)) {
            return prefix;
        }
        List<Content> selected = new ArrayList<>(cap);
        int freeSlots = cap - protectedRanks.size();
        for (int rank = 0; selected.size() < cap; rank++) {
            if (protectedRanks.contains(rank)) {
                selected.add(ranked.get(rank));
            } else if (freeSlots > 0) {
                selected.add(ranked.get(rank));
                freeSlots--;
            }
        }
        return selected;
    }

    private static boolean locatorScanStopped() {
        if (Thread.currentThread().isInterrupted()) {
            return true;
        }
        var budget = TimeBudgetContext.get();
        return budget != null && budget.expired();
    }

    private static String locatorKey(Content doc) {
        String key = EvidenceSignals.strongCitationKey(doc);
        return key.startsWith("url:") && key.endsWith("/") ? key.substring(0, key.length() - 1) : key;
    }

    private static boolean matchesLocatorPassage(String query, Content doc, String key, List<String> queryWords,
                                                 Set<String> queryPhrases, List<String> anchors) {
        var segment = doc.textSegment();
        var metadata = segment.metadata();
        Object label = metadata == null ? null : metadata.toMap().get("title");
        int pathStart = key.startsWith("url:") ? key.indexOf('/') : -1;
        String rawTitle = label instanceof String s ? HtmlTextUtil.stripAndCollapse(s) : null;
        String rawBody = HtmlTextUtil.stripAndCollapse(segment.text());
        List<String> slug = lowerCaseTerms(topicTerms(pathStart < 0 ? null : key.substring(pathStart)));
        List<String> title = lowerCaseTerms(topicTerms(rawTitle));
        List<String> body = lowerCaseTerms(topicTerms(rawBody));
        Set<String> words = new LinkedHashSet<>(body);
        words.addAll(title);
        words.addAll(slug);
        if (!anchors.isEmpty()) {
            return words.containsAll(anchors) && queryWords.stream().distinct().filter(words::contains).limit(2).count() == 2;
        }
        if (hasUnqueriedEntityAnchor(rawTitle, rawBody, slug, queryWords)) {
            return false;
        }
        // A trailing bigram or trigram in an unanchored noun phrase may describe a different subject.
        if (queryWords.size() >= 3 && !isInterrogativeQuery(query) && !words.contains(queryWords.get(0))) {
            return false;
        }
        if (queryWords.size() > 3 && !words.contains(queryWords.get(0))
                && queryWords.stream().distinct().filter(words::contains).limit(3).count() < 3) {
            return false;
        }
        return !Collections.disjoint(queryPhrases, topicPhrases(body))
                || !Collections.disjoint(queryPhrases, topicPhrases(title))
                || !Collections.disjoint(queryPhrases, topicPhrases(slug));
    }

    private static boolean isInterrogativeQuery(String query) {
        return query != null && INTERROGATIVE_QUERY_PREFIX.matcher(query).find();
    }

    private static boolean hasUnqueriedEntityAnchor(String rawTitle, String rawBody,
                                                    List<String> slug, List<String> queryWords) {
        Set<String> querySet = new LinkedHashSet<>(queryWords);
        if (rawBody != null && !rawBody.isBlank()) {
            var bodyMatcher = MID_SENTENCE_PROPER_WORD.matcher(rawBody);
            while (bodyMatcher.find()) {
                String candidate = FollowUpTopicCarryoverHelper.stripTrailingParticles(bodyMatcher.group(1));
                if (candidate.length() > 2 && !FollowUpTopicCarryoverHelper.isNonTopicToken(candidate)
                        && !querySet.contains(candidate.toLowerCase(Locale.ROOT))) {
                    return true;
                }
            }
        }
        if (rawTitle != null && !rawTitle.isBlank() && !slug.isEmpty()) {
            Set<String> slugSet = new LinkedHashSet<>(slug);
            var titleMatcher = TITLE_PROPER_WORD.matcher(rawTitle);
            while (titleMatcher.find()) {
                String candidate = FollowUpTopicCarryoverHelper.stripTrailingParticles(titleMatcher.group(1));
                String lower = candidate.toLowerCase(Locale.ROOT);
                if (candidate.length() > 2 && !FollowUpTopicCarryoverHelper.isNonTopicToken(candidate)
                        && slugSet.contains(lower) && !querySet.contains(lower)) {
                    return true;
                }
            }
        }
        return false;
    }

    private static List<String> topicTerms(String text) {
        if (text == null || text.isBlank()) {
            return List.of();
        }
        return TOPIC_WORD_SEPARATOR.splitAsStream(text)
                .filter(word -> word.length() > 1 && !FollowUpTopicCarryoverHelper.isNonTopicToken(word))
                .map(FollowUpTopicCarryoverHelper::stripTrailingParticles)
                .toList();
    }

    private static List<String> lowerCaseTerms(List<String> terms) {
        return terms.stream().map(word -> word.toLowerCase(Locale.ROOT)).toList();
    }

    private static Set<String> topicPhrases(List<String> words) {
        Set<String> phrases = new LinkedHashSet<>();
        for (int index = 1; index < words.size(); index++) {
            phrases.add(words.get(index - 1) + " " + words.get(index));
        }
        return phrases;
    }

    private static List<Content> rerank(String query, List<Content> candidates, int keepN,
                                        Map<String, Set<String>> rules, RerankKnobResolver.Resolved knobs,
                                        BiFunction<String, Boolean, CrossEncoderReranker> selectReranker) {
        try {
            return selectReranker.apply(knobs.backend(), knobs.onnxEnabled()).rerank(query, candidates, keepN, rules);
        } catch (Exception failure) {
            try {
                TraceStore.put("rerank.fallback", true);
                TraceStore.put("rerank.fallback.reason", "exception");
                TraceStore.put("rerank.fallback.error", "reranker_failed");
            } catch (Exception ignored) {
                ChatWorkflowTraceSuppressions.traceSuppressed("rerank.exceptionFallbackTrace", ignored);
            }
            String error = String.valueOf(failure);
            LOG.warn("[ChatService] Reranker failed. Falling back to unreranked candidates. err={}",
                    String.format("errorHash=%s errorLength=%d", SafeRedactor.hashValue(error), error.length()));
            return List.of();
        }
    }

    private static List<Content> firstDocuments(List<Content> candidates, int keepN) {
        return candidates.stream().limit(Math.max(1, keepN)).toList();
    }
}
