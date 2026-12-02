package com.example.lms.service;

import com.example.lms.nlp.QueryIntentSignals;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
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
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.BiFunction;
import java.util.regex.Pattern;

/** Selects the evidence passed from initial retrieval to the rest of the chat workflow. */
final class ChatRerankStep {
    private static final Logger LOG = LoggerFactory.getLogger(ChatWorkflow.class);
    private static final Pattern PROFILE_PATH = Pattern.compile(
            "(?i)^https?://[^/?#]+/(?:[^?#]*/)?(?:profile|about|artist|bio)(?:\\.[a-z0-9]+)?(?:[/#?]|$)");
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
        long rerankStartedNs = System.nanoTime();
        try {
            return runMeasured(query, fused, retrievalCompleted, reusePriorWebEvidence, defaultKeepN,
                    knobs, signals, hints, rules, selectReranker, freshWebSearch);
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
                                      boolean freshWebSearch) {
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
        List<Content> candidates = selectCandidates(preserveIdentity(fused, identity, keepN), keepN, knobs);
        QueryIntentSignals.IntentSignalResult comparisonIntent = comparisonIntent(query);
        List<Content> topDocs;
        if (candidates.size() <= 1 || ("LITE_RAG".equals(TraceStore.get("rag.dynamic.route"))
                && fused.size() <= keepN && comparisonIntent != null && !comparisonIntent.comparisonDetected())) {
            TraceStore.put("rerank", "skipped_sufficient_lite");
            topDocs = firstDocuments(candidates, keepN);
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
        topDocs = preserveComparisonOperands(anchors, candidates, topDocs, keepN, identity);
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

    private static List<Content> selectCandidates(List<Content> fused, int keepN, RerankKnobResolver.Resolved knobs) {
        List<Content> selected = fused;
        int candidateCap = fused.size();
        try {
            if (knobs.ceTopK() != null && knobs.ceTopK() > 0) {
                candidateCap = Math.max(keepN, Math.min(candidateCap, knobs.ceTopK()));
                if (candidateCap < fused.size()) {
                    selected = fused.subList(0, candidateCap);
                }
                TraceStore.put("rerank.ce.candidateCap", candidateCap);
                TraceStore.put("rerank.ce.candidateCap.override", knobs.ceTopK());
            } else if (knobs.topK() != null && knobs.topK() > 0) {
                candidateCap = Math.max(keepN, Math.min(candidateCap, Math.max(keepN * 2, keepN)));
                if (candidateCap < fused.size()) {
                    selected = fused.subList(0, candidateCap);
                }
                TraceStore.put("rerank.ce.candidateCap", candidateCap);
            }
        } catch (Exception ignored) {
            ChatWorkflowTraceSuppressions.traceSuppressed("rerank.candidateCapTrace", ignored);
        }
        return selected;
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
